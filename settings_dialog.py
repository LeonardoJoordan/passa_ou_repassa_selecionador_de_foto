from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QCheckBox, QComboBox, QSpinBox, QFrame
)
from PySide6.QtCore import QSettings

class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Configurações")
        self.resize(480, 350)

        # Estilo Dark Mode (mesmas cores, só refinando layout/curvas/tipografia)
        self.setStyleSheet("""
            QDialog {
                background-color: #2c3e50;
                color: #ecf0f1;
                border-radius: 10px;
            }
                           
            /* Torna todos os QLabel comuns transparentes */
            QLabel {
                background-color: transparent;
            }

            QLabel#HeaderTitle {
                font-size: 18px;
                font-weight: 600;
                background-color: transparent;
            }

            QLabel#HeaderSubtitle {
                font-size: 12px;
                color: #bdc3c7;
                background-color: transparent;
            }

            QGroupBox {
                border: 1px solid #5d6d7e;
                margin-top: 18px;
                font-weight: bold;
                color: #ecf0f1;
                border-radius: 6px;
                padding-top: 18px;
                padding-left: 10px;
                padding-right: 10px;
                padding-bottom: 10px;
                background-color: #273646;
            }

            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 8px;
                background-color: transparent;
            }

            QCheckBox {
                spacing: 8px;
                font-size: 13px;
                color: #ecf0f1;
                background-color: transparent;
            }

            QCheckBox::indicator {
                width: 18px;
                height: 18px;
                border: 1px solid #bdc3c7;
                border-radius: 3px;
                background-color: transparent;
            }

            QCheckBox::indicator:checked {
                background-color: #27ae60;
                border-color: #27ae60;
            }

            QCheckBox::indicator:disabled {
                background-color: #7f8c8d;
                border-color: #7f8c8d;
            }

            QSpinBox {
                background-color: #34495e;
                color: white;
                padding: 5px 8px;
                border: 1px solid #5d6d7e;
                border-radius: 4px;
            }

            QSpinBox::up-button, QSpinBox::down-button {
                border: none;
                background-color: #3b5164;
                width: 18px;
            }

            QSpinBox::up-button:hover, QSpinBox::down-button:hover {
                background-color: #466179;
            }

            QComboBox {
                background-color: #34495e;
                color: white;
                padding: 6px 8px;
                border: 1px solid #5d6d7e;
                border-radius: 4px;
                min-width: 180px;
            }

            QComboBox::drop-down {
                border: none;
                width: 22px;
                background-color: #3b5164;
            }

            QComboBox::down-arrow {
                width: 10px;
                height: 10px;
            }

            QPushButton {
                padding: 8px 16px;
                border-radius: 4px;
                font-weight: bold;
            }

            QPushButton#PrimaryButton {
                background-color: #27ae60;
                color: white;
                border: none;
            }

            QPushButton#PrimaryButton:hover {
                background-color: #2ecc71;
            }

            QPushButton#SecondaryButton {
                background-color: transparent;
                color: #ecf0f1;
                border: 1px solid #5d6d7e;
            }

            QPushButton#SecondaryButton:hover {
                background-color: #34495e;
            }

            QFrame#line {
                background-color: #5d6d7e;
            }
        """)

        self.settings = QSettings("LeonardoSoft", "SelecionadorFotos")

        # --- LAYOUT PRINCIPAL ---
        main_layout = QVBoxLayout(self)
        main_layout.setSpacing(14)
        main_layout.setContentsMargins(18, 18, 18, 18)

        # CABEÇALHO
        header_layout = QVBoxLayout()
        lbl_title = QLabel("Otimização de Exportação")
        lbl_title.setObjectName("HeaderTitle")

        self.lbl_subtitle = QLabel(
            "Todos os arquivos serão convertidos para JPEG. "
            "Defina tamanho, qualidade e tratamento de colisões."
        )
        self.lbl_subtitle.setObjectName("HeaderSubtitle")
        self.lbl_subtitle.setWordWrap(True)

        header_layout.addWidget(lbl_title)
        header_layout.addWidget(self.lbl_subtitle)
        main_layout.addLayout(header_layout)

        line = QFrame()
        line.setObjectName("line")
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        main_layout.addWidget(line)
        
        # --- SEÇÃO 1: DATAÇÃO DA PASTA ---
        self.chk_auto_date = QCheckBox(
            "Adicionar data ou intervalo ao nome da pasta (AA.MM.DD - )"
        )
        self.chk_auto_date.setToolTip(
            "Usa automaticamente as datas de criação das fotos. Se elas não "
            "estiverem disponíveis, pede confirmação sugerindo a última modificação."
        )
        main_layout.addWidget(self.chk_auto_date)
        
        line_2 = QFrame()
        line_2.setObjectName("line") # Reusa o estilo claro e sólido
        line_2.setFrameShape(QFrame.HLine)
        line_2.setFrameShadow(QFrame.Sunken)
        main_layout.addWidget(line_2)

        # --- SEÇÃO 2: OTIMIZAÇÃO DA EXPORTAÇÃO ---

        # 1. Redimensionar
        row_resize = QHBoxLayout()
        self.chk_resize = QCheckBox("Redimensionar o lado maior do arquivo:")
        self.chk_resize.toggled.connect(self.on_resize_toggled)

        self.spin_resize = QSpinBox()
        self.spin_resize.setRange(100, 3000)
        self.spin_resize.setSuffix(" px")
        self.spin_resize.setValue(1920)
        self.spin_resize.setEnabled(False)

        row_resize.addWidget(self.chk_resize)
        row_resize.addStretch()
        row_resize.addWidget(self.spin_resize)

        main_layout.addLayout(row_resize)

        # 2. Qualidade
        row_quality = QHBoxLayout()
        self.chk_quality = QCheckBox("Definir qualidade JPEG:")
        self.chk_quality.toggled.connect(self.on_quality_toggled)

        self.spin_quality = QSpinBox()
        self.spin_quality.setRange(10, 100)
        self.spin_quality.setSuffix("%")
        self.spin_quality.setValue(75)
        self.spin_quality.setEnabled(False)

        row_quality.addWidget(self.chk_quality)
        row_quality.addStretch()
        row_quality.addWidget(self.spin_quality)

        main_layout.addLayout(row_quality)

        row_exposure = QHBoxLayout()
        self.combo_exposure = QComboBox()
        self.combo_exposure.addItem("Leve", "light")
        self.combo_exposure.addItem("Normal", "normal")
        self.combo_exposure.addItem("Forte", "strong")
        row_exposure.addWidget(QLabel("Intensidade da correção de exposição:"))
        row_exposure.addStretch()
        row_exposure.addWidget(self.combo_exposure)
        main_layout.addLayout(row_exposure)

        row_collision = QHBoxLayout()
        collision_label = QLabel("Quando o arquivo JPEG já existir:")
        self.combo_collision = QComboBox()
        self.combo_collision.addItem("Perguntar", "ask")
        self.combo_collision.addItem("Renomear automaticamente", "rename")
        self.combo_collision.addItem("Ignorar", "skip")
        row_collision.addWidget(collision_label)
        row_collision.addStretch()
        row_collision.addWidget(self.combo_collision)
        main_layout.addLayout(row_collision)
        
        line_3 = QFrame()
        line_3.setObjectName("line") # Reusa o estilo claro e sólido
        line_3.setFrameShape(QFrame.HLine)
        line_3.setFrameShadow(QFrame.Sunken)
        main_layout.addWidget(line_3)

        # Espaço antes dos botões
        main_layout.addStretch()

        # RODAPÉ: BOTÕES
        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch()

        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.setObjectName("SecondaryButton")
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_save = QPushButton("Salvar Preferências")
        self.btn_save.setObjectName("PrimaryButton")
        self.btn_save.clicked.connect(self.save_and_close)

        buttons_layout.addWidget(self.btn_cancel)
        buttons_layout.addWidget(self.btn_save)

        main_layout.addLayout(buttons_layout)

        # Carregar tudo
        self.load_settings()
        self._fit_height_to_text()

    def _fit_height_to_text(self):
        """Reserva a altura do subtítulo, que quebra em mais de uma linha."""
        for label in self.findChildren(QLabel):
            label.ensurePolished()
        self.setMinimumWidth(480)
        margins = self.layout().contentsMargins()
        width = 480 - margins.left() - margins.right()
        self.lbl_subtitle.setMinimumHeight(self.lbl_subtitle.heightForWidth(width))
        self.adjustSize()

    # --- LÓGICA DE INTERFACE ---

    def on_resize_toggled(self, checked):
        self.spin_resize.setEnabled(checked)

    def on_quality_toggled(self, checked):
        self.spin_quality.setEnabled(checked)

    # --- PERSISTÊNCIA ---

    def load_settings(self):
        # 1. Datação Automática
        is_auto_date = self.settings.value("auto_date", False, type=bool)
        self.chk_auto_date.setChecked(is_auto_date)

        # 2. Resize
        has_resize = self.settings.value("use_resize", False, type=bool)
        self.chk_resize.setChecked(has_resize)
        self.spin_resize.setValue(self.settings.value("resize_value", 1920, type=int))

        # 3. Qualidade
        has_quality = self.settings.value("use_quality", False, type=bool)
        self.chk_quality.setChecked(has_quality)
        self.spin_quality.setValue(self.settings.value("quality_value", 75, type=int))

        strength = self.settings.value("exposure_strength", "normal", type=str)
        self.combo_exposure.setCurrentIndex(
            max(0, self.combo_exposure.findData(strength))
        )

        collision_policy = self.settings.value("collision_policy", "ask", type=str)
        collision_index = self.combo_collision.findData(collision_policy)
        self.combo_collision.setCurrentIndex(max(0, collision_index))
        

    def save_and_close(self):
        # 1. Datação Automática
        self.settings.setValue("auto_date", self.chk_auto_date.isChecked())

        # 2. Resize
        self.settings.setValue("use_resize", self.chk_resize.isChecked())
        self.settings.setValue("resize_value", self.spin_resize.value())

        # 3. Qualidade
        self.settings.setValue("use_quality", self.chk_quality.isChecked())
        self.settings.setValue("quality_value", self.spin_quality.value())
        self.settings.setValue("exposure_strength", self.combo_exposure.currentData())
        self.settings.setValue("collision_policy", self.combo_collision.currentData())

        self.accept()
