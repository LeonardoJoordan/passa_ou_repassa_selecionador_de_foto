from PySide6.QtCore import QDate, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


def style_action_button(button, color):
    button.setStyleSheet(f"""
        QPushButton {{
            background-color: {color};
            color: white;
            padding: 10px;
            font-weight: bold;
            border-radius: 4px;
            border: none;
        }}
        QPushButton:hover {{ background-color: {color}99; }}
    """)


class RatingFilterBar(QWidget):
    main_filter_requested = Signal()
    rating_filter_requested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(5)

        self.main_button = QPushButton("Tudo")
        self.main_button.setFixedHeight(30)
        self.main_button.clicked.connect(self.main_filter_requested)
        layout.addWidget(self.main_button)

        self.rating_buttons = {}
        for rating in range(6):
            button = QPushButton(str(rating))
            button.setCheckable(True)
            button.setFixedSize(30, 30)
            button.clicked.connect(
                lambda checked=False, value=rating: self.rating_filter_requested.emit(value)
            )
            self.rating_buttons[rating] = button
            layout.addWidget(button)

    def update_state(self, active_filters, has_rated_images):
        style_green = "background-color: #27ae60; color: white; border: none; font-weight: bold; border-radius: 4px;"
        style_gray = "background-color: #34495e; color: #bdc3c7; border: 1px solid #5d6d7e; border-radius: 4px;"
        style_orange = "background-color: #e67e22; color: white; border: none; font-weight: bold; border-radius: 4px;"

        if not active_filters and has_rated_images:
            self.main_button.setText("Classificadas")
            self.main_button.setStyleSheet(style_green)
        else:
            self.main_button.setText("Tudo")
            self.main_button.setStyleSheet(style_orange)

        for rating, button in self.rating_buttons.items():
            selected = rating in active_filters
            button.setStyleSheet(style_green if selected else style_gray)
            button.setChecked(selected)


class ExportControlsPanel(QFrame):
    source_requested = Signal()
    include_subfolders_changed = Signal(bool)
    destination_requested = Signal()
    settings_requested = Signal()
    export_requested = Signal()
    clear_selections_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(350)
        self.setStyleSheet("""
            QFrame { background-color: #2c3e50; border-radius: 8px; }
            QLabel { color: #ecf0f1; font-weight: bold; }
            QLineEdit {
                background-color: #34495e;
                color: #fff;
                border: 1px solid #5d6d7e;
                padding: 5px;
                border-radius: 4px;
            }
        """)
        layout = QVBoxLayout(self)
        layout.setSpacing(15)

        self.btn_source = QPushButton("📂 1. Abrir Pasta Origem")
        style_action_button(self.btn_source, "#2980b9")
        self.btn_source.clicked.connect(self.source_requested)

        self.input_source = QLineEdit()
        self.input_source.setPlaceholderText("Caminho da origem...")
        self.input_source.setReadOnly(True)

        self.btn_include_subfolders = QPushButton()
        self.btn_include_subfolders.setCheckable(True)
        self.btn_include_subfolders.setFixedSize(150, 22)
        self.btn_include_subfolders.setToolTip(
            "Procura imagens na pasta selecionada e em todas as subpastas."
        )
        self.btn_include_subfolders.toggled.connect(
            self._on_include_subfolders_toggled
        )
        self.set_include_subfolders_state(False)

        destination_row = QWidget()
        destination_row.setStyleSheet("background-color: transparent;")
        destination_layout = QHBoxLayout(destination_row)
        destination_layout.setContentsMargins(0, 0, 0, 0)
        destination_layout.setSpacing(5)

        self.btn_destination = QPushButton("📁 2. Pasta de Saída (Base)")
        style_action_button(self.btn_destination, "#7f8c8d")
        self.btn_destination.clicked.connect(self.destination_requested)
        destination_layout.addWidget(self.btn_destination)

        self.btn_settings = QPushButton("⚙")
        self.btn_settings.setFixedSize(30, 30)
        self.btn_settings.setStyleSheet("""
            QPushButton {
                background-color: #34495e;
                color: #bdc3c7;
                border: 1px solid #5d6d7e;
                border-radius: 4px;
                font-size: 16px;
            }
            QPushButton:hover { background-color: #2c3e50; color: white; }
        """)
        self.btn_settings.clicked.connect(self.settings_requested)
        destination_layout.addWidget(self.btn_settings)

        self.input_destination = QLineEdit()
        self.input_destination.setPlaceholderText("Ex: C:/Meus Documentos")
        self.input_destination.setReadOnly(True)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setPlaceholderText("Histórico de ações...")
        self.log_box.setStyleSheet("""
            background-color: #222;
            color: #00ff00;
            font-family: monospace;
            font-size: 10px;
            border: 1px solid #444;
        """)

        folder_label = QLabel("3. Nome da nova pasta:")
        self.input_folder_name = QLineEdit()
        self.input_folder_name.setPlaceholderText("Ex: Aniversario_Leo")

        self.btn_export = QPushButton("🚀 CONVERTER E EXPORTAR JPEG")
        style_action_button(self.btn_export, "#27ae60")
        self.btn_export.setFixedHeight(50)
        self.btn_export.clicked.connect(self.export_requested)

        self.status_label = QLabel("Aguardando...")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet(
            "color: #bdc3c7; font-weight: normal; font-size: 11px;"
        )

        self.filter_explanation = QLabel(
            "Filtros de visualização\n"
            "O filtro ativo também limita a exportação."
        )
        self.filter_explanation.setAlignment(Qt.AlignCenter)
        self.filter_explanation.setWordWrap(True)
        self.filter_explanation.setStyleSheet(
            "color: #bdc3c7; font-weight: normal; font-size: 10px;"
        )

        self.btn_clear_selections = QPushButton("Limpar seleções")
        self.btn_clear_selections.setFixedSize(150, 22)
        self.btn_clear_selections.setToolTip(
            "Remove todas as classificações e volta a exibir todas as fotos."
        )
        self.btn_clear_selections.setStyleSheet("""
            QPushButton {
                background-color: #7f8c8d;
                color: white;
                border: none;
                border-radius: 4px;
                font-weight: bold;
                font-size: 9px;
                text-align: center;
                padding: 0;
            }
            QPushButton:hover { background-color: #8f9b9c; }
            QPushButton:pressed { background-color: #6f7c7d; }
            QPushButton:disabled {
                background-color: #596566;
                color: #aeb6b7;
            }
        """)
        self.btn_clear_selections.clicked.connect(
            self.clear_selections_requested
        )

        self.filter_bar = RatingFilterBar()

        layout.addWidget(self.btn_source)
        layout.addWidget(self.input_source)
        layout.addWidget(
            self.btn_include_subfolders,
            0,
            Qt.AlignHCenter,
        )
        layout.addWidget(destination_row)
        layout.addWidget(self.input_destination)
        layout.addWidget(self.log_box)
        layout.addWidget(folder_label)
        layout.addWidget(self.input_folder_name)
        layout.addWidget(self.btn_export)
        layout.addWidget(self.status_label)
        layout.addWidget(self.filter_explanation)
        layout.addWidget(
            self.btn_clear_selections,
            0,
            Qt.AlignHCenter,
        )
        layout.addWidget(self.filter_bar)

    def set_include_subfolders_state(self, checked):
        button = self.btn_include_subfolders
        button.blockSignals(True)
        button.setChecked(bool(checked))
        button.blockSignals(False)
        self._update_include_subfolders_visual(bool(checked))

    def _on_include_subfolders_toggled(self, checked):
        self._update_include_subfolders_visual(checked)
        self.include_subfolders_changed.emit(checked)

    def _update_include_subfolders_visual(self, checked):
        if checked:
            text = "Incluir subpastas: ativado"
            background = "#3d8b5f"
            hover = "#469e6c"
        else:
            text = "Incluir subpastas: desativado"
            background = "#7f8c8d"
            hover = "#8f9b9c"

        self.btn_include_subfolders.setText(text)
        self.btn_include_subfolders.setStyleSheet(f"""
            QPushButton {{
                background-color: {background};
                color: white;
                border: none;
                border-radius: 4px;
                font-weight: bold;
                font-size: 9px;
                text-align: center;
                padding: 0;
            }}
            QPushButton:hover {{
                background-color: {hover};
            }}
            QPushButton:pressed {{
                background-color: {background};
            }}
        """)


class PhotoFilmstrip(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListWidget.IconMode)
        self.setFlow(QListWidget.LeftToRight)
        self.setWrapping(False)
        self.setFixedHeight(170)
        self.setIconSize(QSize(130, 130))
        self.setSpacing(10)
        self.setResizeMode(QListWidget.Adjust)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setStyleSheet("""
            QListWidget { background-color: #2c2c2c; border-top: 2px solid #444; }
            QListWidget::item { color: #eee; }
            QListWidget::item:selected {
                background-color: #2980b9;
                border-radius: 5px;
                border: 2px solid #3498db;
            }
        """)


class FolderDateDialog(QDialog):
    def __init__(self, file_count, suggestion=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Data da pasta")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        title = QLabel(
            f"Escolha a data que será usada no nome da pasta "
            f"de {file_count} fotografia(s)."
        )
        title.setWordWrap(True)
        layout.addWidget(title)

        if suggestion is not None:
            suggestion_label = QLabel(
                "A data de última modificação mais antiga dos arquivos "
                "foi colocada como sugestão. "
                "Confirme ou escolha a data correta:"
            )
            initial_date = QDate(
                suggestion.year,
                suggestion.month,
                suggestion.day,
            )
        else:
            suggestion_label = QLabel(
                "Não foi possível obter uma sugestão dos arquivos. "
                "Escolha a data correta para a pasta:"
            )
            initial_date = QDate.currentDate()
        suggestion_label.setWordWrap(True)
        layout.addWidget(suggestion_label)

        self.date_edit = QDateEdit(initial_date)
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd/MM/yyyy")
        layout.addWidget(self.date_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_date(self):
        value = self.date_edit.date()
        return value.toPython()
