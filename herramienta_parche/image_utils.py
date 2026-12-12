# image_utils.py
# Utilidades de imagen basadas en numpy para la Herramienta Parche.
import math

try:
    import numpy as np
except ImportError:  # Krita sin numpy: el plugin avisará al usuario
    np = None

# Tamaño máximo (en celdas) de la rejilla donde se calcula la adaptación de luz/color.
# Nivel de calidad 0..3 (3 = render final).
_BLOQUES = {0: 96, 1: 192, 2: 384, 3: 512}


def numpy_disponible():
    return np is not None


# ---------------------------------------------------------------------------
# Suma / media de caja (separable, con sumas acumuladas -> O(n) sin importar r)
# ---------------------------------------------------------------------------
def _suma_caja_eje(a, r, eje):
    n = a.shape[eje]
    r = max(0, min(int(r), n))
    if r == 0:
        return a.astype(np.float64)
    pad = [(0, 0)] * a.ndim
    pad[eje] = (r, r)
    p = np.pad(a, pad, mode="constant")
    c = np.cumsum(p, axis=eje, dtype=np.float64)
    cero = np.zeros_like(np.take(c, [0], axis=eje))
    c = np.concatenate([cero, c], axis=eje)
    alto = np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=eje)
    bajo = np.take(c, np.arange(0, n), axis=eje)
    return alto - bajo


def suma_caja(a, r):
    """Suma en ventana (2r+1)x(2r+1) con relleno de ceros. Vale para (h,w) y (h,w,c)."""
    return _suma_caja_eje(_suma_caja_eje(a, r, 0), r, 1)


def media_caja(a, r):
    return suma_caja(a, r) / float((2 * r + 1) ** 2)


# ---------------------------------------------------------------------------
# Suavizado de la máscara (feather)
# ---------------------------------------------------------------------------
def desenfocar_mascara(mascara, radio, tipo):
    """
    mascara: float32 (h, w) en 0..1
    tipo: 0 = Box, 1 = Gaussiano aproximado (3 pasadas de box)
    """
    if radio <= 0:
        return mascara
    if tipo == 0:
        res = media_caja(mascara, radio)
    else:
        res = mascara.astype(np.float64)
        r = max(1, radio // 3)
        for _ in range(3):
            res = media_caja(res, r)
    return np.clip(res, 0.0, 1.0).astype(np.float32)


# ---------------------------------------------------------------------------
# Adaptación de luz y color (equivalente simplificado a la "Difusión" de Photoshop)
# ---------------------------------------------------------------------------
def calcular_difusion(destino, origen, peso, nivel=3):
    """
    Calcula una corrección suave d = destino - origen para el interior del parche,
    propagando las diferencias medidas en el anillo que rodea la selección.

        resultado = muestra + k * d

    La muestra aporta la TEXTURA y d aporta la LUZ/COLOR del entorno.

    destino, origen: float32 (h, w, 3)
    peso: float32 (h, w), 1 donde el píxel es anillo válido (fuera de la selección)
    """
    h, w = peso.shape
    vacio = np.zeros((h, w, 3), np.float32)
    if float(peso.sum()) < 8:
        return vacio

    s = max(1, int(math.ceil(max(h, w) / float(_BLOQUES.get(nivel, 384)))))
    d = (destino - origen).astype(np.float64) * peso[..., None]
    hc, wc = -(-h // s), -(-w // s)

    if s > 1:
        ph, pw = hc * s - h, wc * s - w
        d = np.pad(d, ((0, ph), (0, pw), (0, 0)))
        pe = np.pad(peso.astype(np.float64), ((0, ph), (0, pw)))
        num = d.reshape(hc, s, wc, s, 3).sum(axis=(1, 3))
        den = pe.reshape(hc, s, wc, s).sum(axis=(1, 3))
    else:
        num, den = d, peso.astype(np.float64)

    # Multiescala: cada píxel usa la ventana más pequeña que contenga suficiente anillo
    res = np.zeros((hc, wc, 3), np.float32)
    hecho = np.zeros((hc, wc), bool)
    minimo = 24.0
    tope = max(hc, wc)
    r = 1
    while True:
        ns = suma_caja(num, r)
        ds = suma_caja(den, r)
        ok = (~hecho) & (ds >= minimo)
        if ok.any():
            res[ok] = (ns[ok] / ds[ok][:, None]).astype(np.float32)
            hecho |= ok
        if hecho.all() or r >= tope:
            break
        r *= 2

    # Suavizado final para evitar escalones entre escalas
    unos = suma_caja(np.ones((hc, wc), np.float64), 2)
    for _ in range(2):
        res = (suma_caja(res, 2) / unos[..., None]).astype(np.float32)

    if s > 1:
        res = np.repeat(np.repeat(res, s, axis=0), s, axis=1)[:h, :w]
    return res


# ---------------------------------------------------------------------------
# Muestreo con rotación (bilineal o vecino más cercano)
# ---------------------------------------------------------------------------
def muestrear(leer, sx, sy, ancho_doc, alto_doc, rapido):
    """
    leer(x, y, w, h) -> float32 (h, w, 4)
    sx, sy: coordenadas de origen (float, array (H, W)) en coordenadas del documento.
    Devuelve (pixeles float32 (H, W, 4), valido bool (H, W)).
    """
    valido = (sx >= 0) & (sx <= ancho_doc - 1) & (sy >= 0) & (sy <= alto_doc - 1)
    if not valido.any():
        return np.zeros(sx.shape + (4,), np.float32), valido

    sxc = np.clip(sx, 0, ancho_doc - 1)
    syc = np.clip(sy, 0, alto_doc - 1)
    x0 = np.floor(sxc).astype(np.int32)
    y0 = np.floor(syc).astype(np.int32)

    minx = int(x0[valido].min())
    maxx = int(min(ancho_doc - 1, x0[valido].max() + 1))
    miny = int(y0[valido].min())
    maxy = int(min(alto_doc - 1, y0[valido].max() + 1))
    bw, bh = maxx - minx + 1, maxy - miny + 1
    buf = leer(minx, miny, bw, bh)

    if rapido:
        xn = np.clip(np.rint(sxc).astype(np.int32) - minx, 0, bw - 1)
        yn = np.clip(np.rint(syc).astype(np.int32) - miny, 0, bh - 1)
        return buf[yn, xn], valido

    xi0 = np.clip(x0 - minx, 0, bw - 1)
    yi0 = np.clip(y0 - miny, 0, bh - 1)
    xi1 = np.clip(xi0 + 1, 0, bw - 1)
    yi1 = np.clip(yi0 + 1, 0, bh - 1)
    fx = (sxc - x0).astype(np.float32)[..., None]
    fy = (syc - y0).astype(np.float32)[..., None]

    arriba = buf[yi0, xi0] * (1 - fx) + buf[yi0, xi1] * fx
    abajo = buf[yi1, xi0] * (1 - fx) + buf[yi1, xi1] * fx
    return (arriba * (1 - fy) + abajo * fy).astype(np.float32), valido
