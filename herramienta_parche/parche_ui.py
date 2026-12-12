# parche_ui.py
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QSpinBox, QFrame, QComboBox, QSlider, QWidget,  QCheckBox
)
from PyQt5.QtCore import Qt, QPoint, QTimer, pyqtSignal


class SliderSpinBox(QWidget):
    """
    Widget personalizado que combina un QSlider y un QSpinBox.
    Ideal para imitar el comportamiento de los filtros nativos de Krita.
    """
    valueChanged = pyqtSignal(int)

    def __init__(self, parent=None, min_val=0, max_val=100, default_val=0, suffix="", step=1):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Barra de arrastre
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(min_val, max_val)
        self.slider.setValue(default_val)
        self.slider.setSingleStep(step)
        self.slider.setPageStep(step * 10)

        # Caja de número
        self.spinbox = QSpinBox()
        self.spinbox.setRange(min_val, max_val)
        self.spinbox.setValue(default_val)
        self.spinbox.setSingleStep(step)
        self.spinbox.setSuffix(suffix)
        self.spinbox.setFixedWidth(75) # Ancho fijo para que se vea ordenado

        layout.addWidget(self.slider)
        layout.addWidget(self.spinbox)

        # Sincronización bidireccional
        self.slider.valueChanged.connect(self.spinbox.setValue)
        self.spinbox.valueChanged.connect(self.slider.setValue)
        
        # Reenviar señal
        self.spinbox.valueChanged.connect(self.valueChanged.emit)

    def value(self):
        return self.spinbox.value()

    def setValue(self, val):
        # Ambos a la vez: con las señales bloqueadas no se sincronizan solos
        self.slider.setValue(val)
        self.spinbox.setValue(val)

    def minimum(self):
        return self.spinbox.minimum()

    def maximum(self):
        return self.spinbox.maximum()

    def blockSignals(self, block):
        super().blockSignals(block)
        self.slider.blockSignals(block)
        self.spinbox.blockSignals(block)


class DragPad(QFrame):
    IDLE_STYLE = (
        "background-color: #222; border: 1px solid #444; border-radius: 5px;"
    )
    ACTIVE_STYLE = (
        "background-color: #1a1a2a; border: 1px solid #6688cc; border-radius: 5px;"
    )

    def __init__(self, parent=None, callback=None, release_callback=None):
        super().__init__(parent)
        self.callback, self.release_callback = callback, release_callback
        self.setFrameStyle(QFrame.Panel | QFrame.Sunken)
        self.setMinimumSize(200, 100)
        self.setStyleSheet(self.IDLE_STYLE)
        self.setCursor(Qt.OpenHandCursor)
        self.last_pos = QPoint()
        self._arrastrando = False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._arrastrando = True
            self.last_pos = event.pos()
            self.setStyleSheet(self.ACTIVE_STYLE)
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._arrastrando and (event.buttons() & Qt.LeftButton):
            delta = event.pos() - self.last_pos
            self.last_pos = event.pos()
            if self.callback:
                self.callback(delta.x(), delta.y())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._arrastrando:
            self._arrastrando = False
            self.setStyleSheet(self.IDLE_STYLE)
            self.setCursor(Qt.OpenHandCursor)
            if self.release_callback:
                self.release_callback()


class ParcheDialog(QDialog):
    def __init__(self, parent=None, update_callback=None):
        super().__init__(parent)
        self.setWindowTitle("Herramienta Parche")
        self.update_callback = update_callback

        self.timer_final = QTimer()
        self.timer_final.setSingleShot(True)
        self.timer_final.timeout.connect(self.solicitar_render_final)

        # Agrupa las peticiones de vista previa: solo se renderiza el último valor
        self.timer_previa = QTimer()
        self.timer_previa.setSingleShot(True)
        self.timer_previa.timeout.connect(self._lanzar_previa)
        self._nivel_pend = 1

        self._ui_lista = False

        layout = QVBoxLayout()

        # --- Modo ---
        layout.addWidget(QLabel("Modo:"))
        self.combo_modo = QComboBox()
        self.combo_modo.addItems([
            "Origen (la selección es el defecto; arrastra a la zona buena)",
            "Destino (la selección es la muestra; arrastra para copiarla)",
        ])
        self.combo_modo.currentIndexChanged.connect(self._on_value_changed)
        layout.addWidget(self.combo_modo)

        layout.addWidget(QLabel("Área de Arrastre:"))
        layout.addWidget(DragPad(self, self.manejar_arrastre, self.solicitar_render_final))

        layout.addWidget(QLabel("Calidad durante el arrastre (Fluidez):"))
        self.combo_calidad = QComboBox()
        self.combo_calidad.addItems(["Baja", "Media", "Alta"])
        self.combo_calidad.setCurrentIndex(0)
        layout.addWidget(self.combo_calidad)

        # --- Mostrar seleccion ---

        self.chk_preview = QCheckBox("Mostrar Seleccion")
        self.chk_preview.setChecked(True)
        self.chk_preview.setToolTip(
            "Desactívala para ocultar la seleccion de la imagen" 
        )
        self.chk_preview.stateChanged.connect(self._on_value_changed)
        layout.addWidget(self.chk_preview)


        # --- Controles con Slider ---
        layout.addWidget(QLabel("Offset X:"))
        self.spin_x = SliderSpinBox(min_val=-500, max_val=500)
        self.spin_x.valueChanged.connect(self._on_value_changed)
        layout.addWidget(self.spin_x)

        layout.addWidget(QLabel("Offset Y:"))
        self.spin_y = SliderSpinBox(min_val=-500, max_val=500)
        self.spin_y.valueChanged.connect(self._on_value_changed)
        layout.addWidget(self.spin_y)

        layout.addWidget(QLabel("Rotación (Grados):"))
        self.spin_rotacion = SliderSpinBox(min_val=-180, max_val=180, suffix=" °")
        self.spin_rotacion.valueChanged.connect(self._on_value_changed)
        layout.addWidget(self.spin_rotacion)

        self.btn_reset = QPushButton("Resetear Transformación")
        self.btn_reset.setStyleSheet("background-color: #442222;")
        self.btn_reset.clicked.connect(self.reset_transformacion)
        layout.addWidget(self.btn_reset)

        # --- Mezcla estilo Photoshop ---
        layout.addWidget(QLabel("Difusión (adaptar luz y color al entorno):"))
        self.spin_adaptacion = SliderSpinBox(min_val=0, max_val=100, default_val=80, suffix=" %")
        self.spin_adaptacion.valueChanged.connect(self._on_value_changed)
        layout.addWidget(self.spin_adaptacion)

        layout.addWidget(QLabel("Opacidad del parche (Transparente):"))
        self.spin_opacidad = SliderSpinBox(min_val=0, max_val=100, default_val=100, suffix=" %")
        self.spin_opacidad.valueChanged.connect(self._on_value_changed)
        layout.addWidget(self.spin_opacidad)

        layout.addWidget(QLabel("Suavizado de Bordes (Feather):"))
        self.spin_feather = SliderSpinBox(min_val=0, max_val=100, default_val=0)
        self.spin_feather.valueChanged.connect(self._on_value_changed)
        layout.addWidget(self.spin_feather)

        layout.addWidget(QLabel("Tipo de Suavizado:"))
        self.combo_blur = QComboBox()
        self.combo_blur.addItems(["Box (Rápido)", "Gaussian (Suave)"])
        self.combo_blur.currentIndexChanged.connect(self._on_value_changed)
        layout.addWidget(self.combo_blur)

        botones = QHBoxLayout()
        self.btn_cancelar = QPushButton("Cancelar")
        self.btn_cancelar.clicked.connect(self.reject)
        botones.addWidget(self.btn_cancelar)

        self.btn_confirmar = QPushButton("Aplicar Parche")
        self.btn_confirmar.setStyleSheet("background-color: #224422; font-weight: bold; padding: 4px 12px;")
        self.btn_confirmar.clicked.connect(self.accept)
        botones.addWidget(self.btn_confirmar)
        layout.addLayout(botones)

        self.setLayout(layout)
        self._ui_lista = True

    # ------------------------------------------------------------------
    def parametros(self):
        return {
            "x": self.spin_x.value(),
            "y": self.spin_y.value(),
            "angulo": self.spin_rotacion.value(),
            "modo": self.combo_modo.currentIndex(),
            "feather": self.spin_feather.value(),
            "blur": self.combo_blur.currentIndex(),
            "adaptacion": self.spin_adaptacion.value(),
            "opacidad": self.spin_opacidad.value(),
            "preview": self.chk_preview.isChecked()
        }

    def _on_value_changed(self):
        if not self._ui_lista:
            return
        self._pedir_previa(1)
        self.timer_final.start(250)

    def reset_transformacion(self):
        for s in [self.spin_x, self.spin_y, self.spin_rotacion]:
            s.blockSignals(True)
            s.setValue(0)
            s.blockSignals(False)
        self.timer_previa.stop()
        self.solicitar_previa(3)

    def manejar_arrastre(self, dx, dy):
        nuevo_x = max(self.spin_x.minimum(), min(self.spin_x.maximum(), self.spin_x.value() + dx))
        nuevo_y = max(self.spin_y.minimum(), min(self.spin_y.maximum(), self.spin_y.value() + dy))

        self.spin_x.blockSignals(True)
        self.spin_y.blockSignals(True)
        self.spin_x.setValue(nuevo_x)
        self.spin_y.setValue(nuevo_y)
        self.spin_x.blockSignals(False)
        self.spin_y.blockSignals(False)

        self._pedir_previa(self.combo_calidad.currentIndex())
        self.timer_final.start(300)

    def _pedir_previa(self, nivel):
        """Pide una vista previa; las peticiones seguidas se unen en una sola."""
        self._nivel_pend = nivel
        if not self.timer_previa.isActive():
            self.timer_previa.start(40)

    def _lanzar_previa(self):
        self.solicitar_previa(self._nivel_pend)

    def done(self, resultado):
        # Sin temporizadores pendientes una vez cerrado el diálogo
        self.timer_previa.stop()
        self.timer_final.stop()
        super().done(resultado)

    def solicitar_previa(self, nivel=3):
        if self.update_callback:
            self.update_callback(self.parametros(), nivel)

    def solicitar_render_final(self):
        self.timer_previa.stop()
        self.solicitar_previa(3)
