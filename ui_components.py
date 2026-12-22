from PySide6.QtCore import QDate, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


CHECKBOX_STYLE = """
    QCheckBox { background: transparent; color: #ecf0f1; spacing: 8px; }
    QCheckBox:disabled { color: #7f8c8d; }
    QCheckBox::indicator {
        width: 16px; height: 16px;
        border: 1px solid #bdc3c7; border-radius: 3px;
    }
    QCheckBox::indicator:checked {
        background-color: #27ae60; border-color: #27ae60;
    }
"""


def style_action_button(button, color):
    hover = QColor(color).lighter(115).name()
    button.setStyleSheet(f"""
        QPushButton {{
            background-color: {color};
            color: white;
            padding: 10px;
            font-weight: bold;
            border-radius: 4px;
            border: none;
        }}
        QPushButton:hover {{ background-color: {hover}; }}
        QPushButton:disabled {{ background-color: #596566; color: #aeb6b7; }}
    """)


class RatingFilterBar(QWidget):
    main_filter_requested = Signal()
    rating_filter_requested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.main_button = QPushButton("Tudo")
        self.main_button.setFixedHeight(30)
        self.main_button.clicked.connect(self.main_filter_requested)
        layout.addWidget(self.main_button)

        ratings_row = QHBoxLayout()
        ratings_row.setSpacing(5)
        self.rating_buttons = {}
        for rating in range(6):
            button = QPushButton(str(rating))
            button.setCheckable(True)
            button.setFixedHeight(40)
            button.setMinimumWidth(30)
            button.setToolTip(
                f"Mostrar fotos com nota {rating}" if rating else "Mostrar fotos sem nota"
            )
            button.clicked.connect(
                lambda checked=False, value=rating: self.rating_filter_requested.emit(value)
            )
            self.rating_buttons[rating] = button
            ratings_row.addWidget(button, 1)
        layout.addLayout(ratings_row)

    def update_counts(self, counts):
        for rating, button in self.rating_buttons.items():
            button.setText(f"{rating}\n({counts.get(rating, 0)})")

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


class ShrinkableArea(QScrollArea):
    """Ocupa a altura exata do conteúdo e só ganha rolagem quando falta espaço."""

    def __init__(self, content, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.setMinimumHeight(80)
        self.setStyleSheet("""
            QScrollArea { border: none; background: transparent; }
            QScrollBar:vertical { background: transparent; width: 12px; }
            QScrollBar::handle:vertical {
                background: #5d6d7e; border-radius: 4px; min-height: 30px; margin-left: 4px;
            }
            QScrollBar::handle:vertical:hover { background: #7f8c8d; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        content.setObjectName("ScrollContent")
        content.setStyleSheet("#ScrollContent { background: transparent; }")
        self.setWidget(content)
        self.viewport().setAutoFillBackground(False)

    def sizeHint(self):
        return self.widget().sizeHint()


class ExportControlsPanel(QFrame):
    source_requested = Signal()
    include_subfolders_changed = Signal(bool)
    destination_requested = Signal()
    settings_requested = Signal()
    export_requested = Signal()
    clear_selections_requested = Signal()
    cancel_export_requested = Signal()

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
        panel_layout = QVBoxLayout(self)
        panel_layout.setSpacing(6)
        options = QWidget()
        layout = QVBoxLayout(options)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.btn_source = QPushButton("📂 1. Abrir Pasta Origem")
        style_action_button(self.btn_source, "#2980b9")
        self.btn_source.clicked.connect(self.source_requested)

        self.input_source = QLineEdit()
        self.input_source.setPlaceholderText("Caminho da origem...")
        self.input_source.setReadOnly(True)

        self.btn_include_subfolders = QCheckBox("Incluir subpastas")
        self.btn_include_subfolders.setStyleSheet(CHECKBOX_STYLE)
        self.btn_include_subfolders.setToolTip(
            "Procura imagens na pasta selecionada e em todas as subpastas."
        )
        self.btn_include_subfolders.toggled.connect(
            self.include_subfolders_changed
        )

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
        self.btn_settings.setFixedSize(36, 36)
        self.btn_settings.setToolTip("Configurações de exportação")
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
        self.log_box.document().setMaximumBlockCount(2000)
        self.log_box.setMinimumHeight(50)
        # Só recebe a sobra: não disputa espaço com as opções acima.
        self.log_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.log_box.setPlaceholderText("Histórico de ações...")
        self.log_box.setStyleSheet("""
            background-color: #222;
            color: #b8c7ce;
            font-family: monospace;
            font-size: 11px;
            border: 1px solid #444;
        """)

        folder_label = QLabel("3. Nome da nova pasta:")
        self.input_folder_name = QLineEdit()
        self.input_folder_name.setPlaceholderText("Ex: Aniversario_Leo")

        self.chk_auto_exposure = QCheckBox("Corrigir exposição automaticamente")
        self.chk_auto_exposure.setStyleSheet(CHECKBOX_STYLE)
        self.chk_auto_exposure.setToolTip(
            "Corrige só a luz das fotos exportadas: exposição, sombras e altas "
            "luzes.\nNão muda as cores nem os arquivos originais. "
            "Ajuste a intensidade em ⚙.\nArquivos RAW são exportados sem esta correção."
        )

        self.btn_export = QPushButton("🚀 CONVERTER E EXPORTAR JPEG")
        style_action_button(self.btn_export, "#27ae60")
        self.btn_export.setFixedHeight(50)
        self.btn_export.clicked.connect(self.export_requested)

        self.btn_cancel_export = QPushButton("Cancelar exportação")
        style_action_button(self.btn_cancel_export, "#c0392b")
        self.btn_cancel_export.clicked.connect(self.cancel_export_requested)
        self.btn_cancel_export.setFixedHeight(50)
        self.btn_cancel_export.hide()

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
            "color: #bdc3c7; font-weight: normal; font-size: 11px;"
        )

        self.btn_clear_selections = QPushButton("Limpar seleções")
        self.btn_clear_selections.setFixedHeight(28)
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
                font-size: 12px;
                padding: 0 14px;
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
        layout.addWidget(self.btn_include_subfolders)
        layout.addWidget(self.filter_explanation)
        layout.addWidget(self.filter_bar)
        layout.addWidget(self.btn_clear_selections, 0, Qt.AlignHCenter)
        layout.addWidget(destination_row)
        layout.addWidget(self.input_destination)
        layout.addWidget(folder_label)
        layout.addWidget(self.input_folder_name)
        layout.addWidget(self.chk_auto_exposure)

        # A exportação fica fora da rolagem para estar sempre à vista.
        self.options_area = ShrinkableArea(options)
        panel_layout.addWidget(self.options_area)
        panel_layout.addWidget(self.btn_export)
        panel_layout.addWidget(self.btn_cancel_export)
        panel_layout.addWidget(self.status_label)
        panel_layout.addWidget(self.log_box, 1)
        self.bottom_spacer = QWidget()
        self.bottom_spacer.setStyleSheet("background: transparent;")
        self.bottom_spacer.hide()
        panel_layout.addWidget(self.bottom_spacer, 1)

    def set_compact(self, compact, show_log):
        self.filter_explanation.setVisible(not compact)
        self.filter_bar.setToolTip(self.filter_explanation.text() if compact else "")
        for button in (self.btn_export, self.btn_cancel_export):
            button.setFixedHeight(40 if compact else 50)
        self.log_box.setVisible(show_log)
        self.bottom_spacer.setVisible(not show_log)
        self.options_area.updateGeometry()

    def set_include_subfolders_state(self, checked):
        button = self.btn_include_subfolders
        button.blockSignals(True)
        button.setChecked(bool(checked))
        button.blockSignals(False)


class ThumbnailDelegate(QStyledItemDelegate):
    """Desenha a miniatura direto do cache, sem guardar uma cópia por item."""

    ITEM_SIZE = QSize(142, 142)
    COMPACT_ITEM_SIZE = QSize(104, 104)
    MARGIN = 6
    LABEL_HEIGHT = 20
    BADGE_SIZE = 26

    def __init__(self, thumbnail_for, rating_for, has_failed, parent=None):
        super().__init__(parent)
        self._thumbnail_for = thumbnail_for
        self._rating_for = rating_for
        self._has_failed = has_failed
        self.item_size = self.ITEM_SIZE

    def sizeHint(self, option, index):
        return self.item_size

    def paint(self, painter, option, index):
        path = index.data(Qt.UserRole)
        margin = self.MARGIN
        cell = option.rect.adjusted(2, 2, -2, -2)
        area = cell.adjusted(margin, margin, -margin, -self.LABEL_HEIGHT - margin)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setPen(Qt.NoPen)
        if option.state & QStyle.State_Selected:
            painter.setBrush(QColor("#2980b9"))
            painter.drawRoundedRect(cell, 5, 5)

        pixmap = self._thumbnail_for(path)
        if pixmap is not None and not pixmap.isNull():
            size = pixmap.size().scaled(area.size(), Qt.KeepAspectRatio)
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(area.center())
            painter.drawPixmap(target, pixmap)
        else:
            target = area
            painter.setBrush(QColor("#3a3a3a"))
            painter.drawRoundedRect(area, 4, 4)
            painter.setPen(QColor("#bdc3c7"))
            text = "Não foi possível\nabrir" if self._has_failed(path) else "…"
            painter.drawText(area, Qt.AlignCenter, text)

        rating = self._rating_for(path)
        if rating:
            self._paint_badge(painter, target, rating)

        label = QRect(area.left(), area.bottom() + 1, area.width(), self.LABEL_HEIGHT)
        painter.setPen(QColor("#eeeeee"))
        painter.setFont(option.font)
        name = option.fontMetrics.elidedText(
            index.data(Qt.DisplayRole) or "", Qt.ElideMiddle, label.width()
        )
        painter.drawText(label, Qt.AlignCenter, name)
        painter.restore()

    def _paint_badge(self, painter, target, rating):
        badge = QRect(0, 0, self.BADGE_SIZE, self.BADGE_SIZE)
        badge.moveTopRight(target.topRight())
        badge.translate(-4, 4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#f1c40f"))
        painter.drawEllipse(badge)
        painter.setPen(QColor("#000000"))
        painter.setFont(QFont("Arial", 11, QFont.Bold))
        painter.drawText(badge, Qt.AlignCenter, str(rating))


class PhotoFilmstrip(QListWidget):
    visible_range_changed = Signal()
    HEIGHT = 166
    COMPACT_HEIGHT = 128

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFlow(QListWidget.LeftToRight)
        self.setWrapping(False)
        self.setUniformItemSizes(True)
        self.setFixedHeight(self.HEIGHT)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setStyleSheet("""
            QListWidget { background-color: #2c2c2c; border-top: 2px solid #444; }
            QScrollBar:horizontal { background: #222; height: 14px; }
            QScrollBar::handle:horizontal {
                background: #5d6d7e; border-radius: 5px; min-width: 40px; margin: 2px;
            }
            QScrollBar::handle:horizontal:hover { background: #7f8c8d; }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
                width: 0;
            }
        """)
        scrollbar = self.horizontalScrollBar()
        scrollbar.valueChanged.connect(self.visible_range_changed)
        scrollbar.rangeChanged.connect(self.visible_range_changed)

    def set_compact(self, compact):
        delegate = self.itemDelegate()
        delegate.item_size = (
            delegate.COMPACT_ITEM_SIZE if compact else delegate.ITEM_SIZE
        )
        self.setFixedHeight(self.COMPACT_HEIGHT if compact else self.HEIGHT)
        self.doItemsLayout()
        if self.currentItem() is not None:
            self.scrollToItem(
                self.currentItem(), QAbstractItemView.PositionAtCenter
            )

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        scrollbar = self.horizontalScrollBar()
        scrollbar.setValue(scrollbar.value() - delta)
        event.accept()

    def visible_paths(self, before, after):
        """Caminhos na tela, depois os próximos e por fim os anteriores."""
        first = self.indexAt(QPoint(4, 40)).row()
        if first < 0:
            return []
        on_screen = self.viewport().width() // self.itemDelegate().item_size.width() + 2
        ahead = self._collect(range(first, self.count()), on_screen + after)
        behind = self._collect(range(first - 1, -1, -1), before)
        return ahead + behind

    def _collect(self, rows, limit):
        paths = []
        for row in rows:
            if len(paths) >= limit:
                break
            item = self.item(row)
            if not item.isHidden():
                paths.append(item.data(Qt.UserRole))
        return paths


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
