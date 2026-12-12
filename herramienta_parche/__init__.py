# __init__.py
from krita import *
import math
from PyQt5.QtWidgets import QMessageBox
from .parche_ui import ParcheDialog
from . import image_utils as iu

np = iu.np


_ACCIONES_SELECCION = (
    "toggle_display_selection", "toggle_selection_visibility", "view_show_selection",
)
# Selecciones por encima de este tamaño (px) hacen lenta la vista previa
_PX_GRANDE = 4000000


def _ventana():
    """Ventana principal de Krita, para que los diálogos queden encima de ella."""
    w = Krita.instance().activeWindow()
    return w.qwindow() if w else None


def _aviso(texto):
    QMessageBox.warning(_ventana(), "Herramienta Parche", texto)


class ParcheExtension(Extension):
    def __init__(self, parent):
        super().__init__(parent)
        self.doc = None
        self.nodo = None
        self.preview = None
        self.prev_rect = None
        self._cache_mask = {}
        self.sel_mask = None
        self._seleccion_visible = True
        self._sel_inicial = None  # estado de "mostrar selección" antes de abrir el diálogo

    def setup(self):
        pass

    def createActions(self, window):
        action = window.createAction("activar_parche_pro", "Parche PRO", "tools/scripts")
        action.triggered.connect(self.iniciar_parche)

    # ------------------------------------------------------------------
    # Función de control de visibilidad
    # ------------------------------------------------------------------
    def _accion_seleccion(self):
        app = Krita.instance()
        for nombre in _ACCIONES_SELECCION:
            act = app.action(nombre)
            if act is not None:
                return act
        return None

    def _estado_seleccion(self):
        """True/False si se puede saber si la selección se muestra; None si no."""
        act = self._accion_seleccion()
        if act is not None and act.isCheckable():
            return act.isChecked()
        return None

    def _alternar_visibilidad_seleccion(self, mostrar: bool):
        act = self._accion_seleccion()
        if act is None:
            return False
        if act.isCheckable():
            if act.isChecked() != mostrar:
                act.trigger()
        else:
            act.trigger()
        return True

    # ------------------------------------------------------------------
    # Flujo principal
    # ------------------------------------------------------------------
    def iniciar_parche(self):
        if np is None:
            _aviso("Este plugin necesita numpy y tu instalación de Krita no lo incluye.")
            return

        doc = Krita.instance().activeDocument()
        if not doc:
            return
        sel = doc.selection()
        if not sel or sel.width() <= 0 or sel.height() <= 0:
            _aviso("Crea primero una selección sobre el área a parchear.")
            return

        nodo = doc.activeNode()
        if nodo is None or nodo.type() != "paintlayer":
            _aviso("Selecciona una capa de pintura (no grupo, vector ni máscara).")
            return
        if (doc.colorModel() != "RGBA" or doc.colorDepth() != "U8"
                or nodo.colorModel() != "RGBA" or nodo.colorDepth() != "U8"):
            _aviso("De momento solo funciona con documentos RGBA de 8 bits por canal.")
            return

        if sel.width() * sel.height() > _PX_GRANDE:
            r = QMessageBox.question(
                _ventana(), "Herramienta Parche",
                "La selección es muy grande ({} x {} px). La vista previa puede "
                "ir lenta y usar mucha memoria.\n\n¿Continuar?".format(
                    sel.width(), sel.height()))
            if r != QMessageBox.Yes:
                return

        self.doc, self.nodo = doc, nodo
        self.doc_w, self.doc_h = doc.width(), doc.height()
        self.sel_x, self.sel_y = sel.x(), sel.y()
        self.sel_w, self.sel_h = sel.width(), sel.height()
        self._cache_mask = {}
        self.prev_rect = None
        self._seleccion_visible = True
        self._sel_inicial = self._estado_seleccion()

        # Máscara de la selección (float 0..1)
        raw = bytes(sel.pixelData(self.sel_x, self.sel_y, self.sel_w, self.sel_h))
        arr = np.frombuffer(raw, dtype=np.uint8)
        n = self.sel_w * self.sel_h
        if arr.size == n * 4:
            arr = arr[3::4]
        elif arr.size != n:
            _aviso("No se pudo leer la selección.")
            return
        self.sel_mask = arr.reshape(self.sel_h, self.sel_w).astype(np.float32) / 255.0

        # Capa temporal de vista previa
        self.preview = doc.createNode("Parche (vista previa)", "paintlayer")
        padre = nodo.parentNode() or doc.rootNode()
        padre.addChildNode(self.preview, nodo)

        dialogo = ParcheDialog(parent=_ventana(), update_callback=None)
        dialogo.update_callback = self.actualizar_vista

        try:
            if dialogo.exec_():
                if not self._aplicar(dialogo.parametros()):
                    _aviso("El parche queda fuera del documento: no se creó ninguna capa.")
        finally:
            # Restaurar la visibilidad de la selección al salir
            if not self._seleccion_visible:
                # Volver al estado que tenía el usuario (puede haberla ocultado antes)
                self._alternar_visibilidad_seleccion(
                    True if self._sel_inicial is None else self._sel_inicial)
                self._seleccion_visible = True

            if self.preview is not None:
                self.preview.remove()
                self.preview = None
            self.doc.refreshProjection()
            self.sel_mask = None
            self._cache_mask = {}
            self.prev_rect = None

    # ------------------------------------------------------------------
    # Vista previa y aplicación final
    # ------------------------------------------------------------------
    def actualizar_vista(self, p, nivel=3):
        if self.preview is None or self.sel_mask is None:
            return

        # Llamar a la función solo si el estado ha cambiado
        if p["preview"] != self._seleccion_visible:
            self._alternar_visibilidad_seleccion(p["preview"])
            self._seleccion_visible = p["preview"]

        rect, res, m = self._render(p, nivel)
        capa = np.where((m > 0)[..., None], res, 0).astype(np.uint8)
        r = self._recortar(rect, capa)
        nuevo = r[0] if r else None

        rects = [q for q in (self.prev_rect, nuevo) if q]
        if not rects:
            return
        ux0 = min(q[0] for q in rects)
        uy0 = min(q[1] for q in rects)
        ux1 = max(q[0] + q[2] for q in rects)
        uy1 = max(q[1] + q[3] for q in rects)

        buf = np.zeros((uy1 - uy0, ux1 - ux0, 4), np.uint8)
        if r:
            (x, y, w, h), a = r
            buf[y - uy0:y - uy0 + h, x - ux0:x - ux0 + w] = a
        self.preview.setPixelData(buf.tobytes(), ux0, uy0, ux1 - ux0, uy1 - uy0)
        self.prev_rect = nuevo
        self.doc.refreshProjection()

    def _aplicar(self, p):
        """No destructivo: el resultado se queda en una capa nueva «Parche»
        encima de la original, que no se toca."""
        self.actualizar_vista(p, 3)       # render final sobre la capa de vista previa
        if self.prev_rect is None:        # nada que mostrar (fuera del documento)
            return False
        self.preview.setName("Parche")
        try:
            self.doc.setActiveNode(self.preview)
        except Exception:
            pass
        self.preview = None               # se conserva en el documento
        return True

    # ------------------------------------------------------------------
    # Núcleo de render
    # ------------------------------------------------------------------
    def _render(self, p, nivel):
        rapido = nivel < 2
        feather = p["feather"]
        pad = feather + 16
        W, H = self.sel_w + 2 * pad, self.sel_h + 2 * pad
        Xs, Ys = self.sel_x - pad, self.sel_y - pad

        ox, oy = p["x"], p["y"]
        origen = (p["modo"] == 0)
        dx, dy = (0, 0) if origen else (ox, oy)
        osx, osy = (ox, oy) if origen else (0, 0)
        DX, DY = Xs + dx, Ys + dy

        mask = self._mascara(pad, feather, p["blur"])

        gx = DX + np.arange(W)
        gy = DY + np.arange(H)
        en_doc = (((gy >= 0) & (gy < self.doc_h))[:, None]
                  & ((gx >= 0) & (gx < self.doc_w))[None, :])

        ang = p["angulo"]
        if ang == 0:
            S = self._leer(Xs + osx, Ys + osy, W, H)
            sxv = Xs + osx + np.arange(W)
            syv = Ys + osy + np.arange(H)
            valido = (((syv >= 0) & (syv < self.doc_h))[:, None]
                      & ((sxv >= 0) & (sxv < self.doc_w))[None, :])
        else:
            a = math.radians(ang)
            c, s = math.cos(a), math.sin(a)
            cxg = self.sel_x + self.sel_w * 0.5
            cyg = self.sel_y + self.sel_h * 0.5
            bx = (gx - dx - cxg).astype(np.float32)[None, :]
            by = (gy - dy - cyg).astype(np.float32)[:, None]
            sx = cxg + bx * c - by * s + osx
            sy = cyg + bx * s + by * c + osy
            S, valido = iu.muestrear(self._leer, sx, sy, self.doc_w, self.doc_h, rapido)

        B = self._leer(DX, DY, W, H)

        m = (mask * en_doc * valido * (p["opacidad"] / 100.0)).astype(np.float32)

        rgbS = S[:, :, :3]
        k = p["adaptacion"] / 100.0
        if k > 0:
            peso = ((mask < 0.004) & en_doc & valido).astype(np.float32)
            d = iu.calcular_difusion(B[:, :, :3], rgbS, peso, nivel)
            parche = np.clip(rgbS + k * d, 0, 255)
        else:
            parche = rgbS

        m3 = m[..., None]
        out = np.empty((H, W, 4), np.float32)
        out[:, :, :3] = B[:, :, :3] * (1 - m3) + parche * m3
        out[:, :, 3] = B[:, :, 3] * (1 - m) + S[:, :, 3] * m
        res = np.clip(np.rint(out), 0, 255).astype(np.uint8)
        return (DX, DY, W, H), res, m

    # ------------------------------------------------------------------
    # Auxiliares
    # ------------------------------------------------------------------
    def _mascara(self, pad, feather, tipo):
        key = (pad, feather, tipo)
        if key not in self._cache_mask:
            if len(self._cache_mask) > 6:
                self._cache_mask.clear()
            base = np.pad(self.sel_mask, pad, mode="constant")
            self._cache_mask[key] = iu.desenfocar_mascara(base, feather, tipo)
        return self._cache_mask[key]

    def _leer(self, x, y, w, h):
        w, h = int(w), int(h)
        if w <= 0 or h <= 0:
            return np.zeros((max(h, 0), max(w, 0), 4), np.float32)
        raw = self.nodo.pixelData(int(x), int(y), w, h)
        a = np.frombuffer(bytes(raw), dtype=np.uint8)
        if a.size != w * h * 4:
            return np.zeros((h, w, 4), np.float32)
        return a.reshape(h, w, 4).astype(np.float32)

    def _recortar(self, rect, arr):
        X, Y, W, H = rect
        x0, y0 = max(0, X), max(0, Y)
        x1, y1 = min(self.doc_w, X + W), min(self.doc_h, Y + H)
        if x1 <= x0 or y1 <= y0:
            return None
        return (x0, y0, x1 - x0, y1 - y0), arr[y0 - Y:y1 - Y, x0 - X:x1 - X]


Krita.instance().addExtension(ParcheExtension(Krita.instance()))
