import os
import time

from PySide6.QtCore import QEvent, QEventLoop, QSettings, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import auto_exposure
import export_service
from app_controller import CullingController
from cache_utils import ByteSizeLRU
from export_service import ExportJob, ExportOptions
from formats import RAW_EXTENSIONS
from image_loader import ImageLoaderWorker
from image_viewer import ZoomablePreview
from settings_dialog import SettingsDialog
from ui_components import (
    ExportControlsPanel,
    FolderDateDialog,
    PhotoFilmstrip,
    ThumbnailDelegate,
)
from rating_store import RatingStore
from workers import BackgroundCall, ExportWorker


def default_rating_store():
    base = QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)
    return RatingStore(os.path.join(base, "SelecionadorFotos", "classificacoes"))


class CullingApp(QMainWindow):
    RATING_KEYS = {"1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "0": 0}
    THUMBNAIL_CACHE_BYTES = 96 * 1024 * 1024
    PREVIEW_CACHE_BYTES = 256 * 1024 * 1024
    ZOOM_IMAGE_MAX_BYTES = 256 * 1024 * 1024
    PREVIEW_LIMIT_RANGE = (720, 2560)
    PREVIEWS_AHEAD = 3
    DEFAULT_SIZE = (1100, 800)
    # Alturas da janela abaixo das quais a interface economiza espaço.
    COMPACT_BELOW = 770
    HIDE_LOG_BELOW = 680
    THUMBNAILS_BEHIND = 50
    THUMBNAILS_AHEAD = 100

    def __init__(self, restore_session=True, rating_store=None):
        super().__init__()
        self.setWindowTitle("Selecionador de Fotos - v1.2.1")
        self.setStyleSheet("background-color: #1e1e1e; color: #ecf0f1;")

        self.settings = QSettings("LeonardoSoft", "SelecionadorFotos")
        if rating_store is None and restore_session:
            rating_store = default_rating_store()
        self.controller = CullingController(rating_store)
        self.current_source_folder = ""
        self.current_dest_base = ""
        self.include_subfolders = (
            self.settings.value("include_subfolders", False, type=bool)
            if restore_session
            else False
        )
        self.thumbnails_cache = ByteSizeLRU(self.THUMBNAIL_CACHE_BYTES)
        self.previews_cache = ByteSizeLRU(self.PREVIEW_CACHE_BYTES)
        self.rating_double_tap_seconds = 0.25
        self.last_rating_tap = {"path": None, "rating": None, "time": 0.0}
        self.held_rating_keys = []
        self.active_sweep_rating = None
        self.pending_zoom_path = None
        self.preview_limit = self.PREVIEW_LIMIT_RANGE[0]
        self.wanted_preview_limit = self.preview_limit
        self.navigation_direction = 1
        self.failed_paths = set()
        self.background_call = None
        self.maximized_before_fullscreen = False
        self.export_worker = None

        # Agrupam eventos em rajada (rolagem, redimensionamento, notas).
        self.thumbnail_timer = self._single_shot_timer(30, self._request_thumbnails)
        self.preview_limit_timer = self._single_shot_timer(
            200, self._apply_preview_limit
        )
        self.save_timer = self._single_shot_timer(500, self._save_ratings)

        self.density = None
        self._build_interface(restore_session)
        self._fit_to_screen()
        self._start_image_worker()
        self._connect_signals()
        if restore_session:
            self.restore_saved_folders()
        self.update_filter_visuals()

    def _single_shot_timer(self, interval, callback):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(interval)
        timer.timeout.connect(callback)
        return timer

    def _build_interface(self, restore_session):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        top_section = QWidget()
        top_layout = QHBoxLayout(top_section)
        top_layout.setContentsMargins(0, 0, 0, 0)

        self.preview_frame = ZoomablePreview()
        self.preview_frame.setStyleSheet(
            "background-color: #000; border: 1px solid #333;"
        )
        self.preview_frame.setMinimumSize(320, 200)
        self.controls = ExportControlsPanel()
        self.controls.set_include_subfolders_state(self.include_subfolders)
        can_correct = auto_exposure.is_available()
        self.controls.chk_auto_exposure.setEnabled(can_correct)
        self.controls.chk_auto_exposure.setChecked(
            can_correct
            and restore_session
            and self.settings.value("auto_exposure", False, type=bool)
        )

        top_layout.addWidget(self.preview_frame, 1)
        top_layout.addWidget(self.controls)

        self.filmstrip = PhotoFilmstrip()
        self.filmstrip.setItemDelegate(
            ThumbnailDelegate(
                self.thumbnails_cache.get,
                self.controller.rating,
                self.failed_paths.__contains__,
                self.filmstrip,
            )
        )
        self.filmstrip.setToolTip(
            "Segure uma nota de 0 a 5 e uma seta para classificar várias fotos rapidamente."
        )
        self.filmstrip.installEventFilter(self)
        self.preview_frame.installEventFilter(self)

        self.btn_toggle_panel = QPushButton("Ocultar painel")
        self.btn_toggle_panel.setToolTip("Mostrar ou ocultar o painel lateral (P)")
        self.btn_fullscreen = QPushButton("Tela cheia")
        self.btn_fullscreen.setToolTip("Tela cheia (F ou F11; Esc para sair)")
        view_buttons = QWidget()
        view_buttons.setStyleSheet("background: transparent; border: none;")
        view_row = QHBoxLayout(view_buttons)
        view_row.setContentsMargins(0, 0, 0, 0)
        view_row.setSpacing(6)
        for button in (self.btn_toggle_panel, self.btn_fullscreen):
            button.setFocusPolicy(Qt.NoFocus)
            button.setStyleSheet(
                "QPushButton { background-color: rgba(52, 73, 94, 210); color: #ecf0f1;"
                " border: none; border-radius: 4px; padding: 5px 12px; }"
                "QPushButton:hover { background-color: #466179; }"
            )
            view_row.addWidget(button)
        self.preview_frame.setCornerWidget(view_buttons)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setStyleSheet("""
            QProgressBar { height: 4px; background-color: #222; border: none; }
            QProgressBar::chunk { background-color: #27ae60; }
        """)

        main_layout.addWidget(top_section, 1)
        main_layout.addWidget(self.filmstrip)
        main_layout.addWidget(self.progress)

    def _connect_signals(self):
        self.controls.source_requested.connect(self.select_source_folder)
        self.controls.include_subfolders_changed.connect(
            self.on_include_subfolders_changed
        )
        self.controls.destination_requested.connect(self.select_dest_base)
        self.controls.settings_requested.connect(self.open_settings_dialog)
        self.controls.export_requested.connect(self.export_files)
        self.controls.clear_selections_requested.connect(
            self.clear_all_selections
        )
        self.controls.filter_bar.main_filter_requested.connect(self.toggle_main_filter)
        self.controls.filter_bar.rating_filter_requested.connect(self.toggle_filter)
        self.controls.chk_auto_exposure.toggled.connect(
            lambda checked: self.settings.setValue("auto_exposure", checked)
        )
        self.controls.cancel_export_requested.connect(self.cancel_export)
        self.btn_toggle_panel.clicked.connect(self.toggle_panel)
        self.btn_fullscreen.clicked.connect(self.toggle_fullscreen)
        QShortcut(QKeySequence(Qt.Key_F11), self, self.toggle_fullscreen)
        self.exit_fullscreen_shortcut = QShortcut(
            QKeySequence(Qt.Key_Escape), self, self.toggle_fullscreen
        )
        self.exit_fullscreen_shortcut.setEnabled(False)
        self.filmstrip.visible_range_changed.connect(self.thumbnail_timer.start)
        self.filmstrip.currentItemChanged.connect(self.on_selection_changed)
        self.preview_frame.signals.max_size_changed.connect(self.handle_preview_resize)

    def _start_image_worker(self):
        self.image_worker = ImageLoaderWorker()
        self.image_worker.signals.thumbnail_loaded.connect(self.add_thumbnail)
        self.image_worker.signals.thumbnail_failed.connect(self.on_thumbnail_failed)
        self.image_worker.signals.preview_loaded.connect(self.update_preview_slot)
        self.image_worker.signals.preview_failed.connect(self.on_preview_failed)
        self.image_worker.signals.full_resolution_loaded.connect(
            self.on_full_resolution_loaded
        )
        self.image_worker.signals.full_resolution_failed.connect(
            self.on_full_resolution_failed
        )
        self.image_worker.start()

    def closeEvent(self, event):
        if self.background_call is not None:
            event.ignore()
            return

        if self.export_worker is not None and self.export_worker.isRunning():
            self.export_worker.request_cancel()
            if not self.export_worker.wait(10000):
                QMessageBox.warning(
                    self,
                    "Exportação em andamento",
                    "O arquivo atual ainda está sendo finalizado com segurança. "
                    "Tente fechar novamente em alguns instantes.",
                )
                event.ignore()
                return

        if not self._save_ratings():
            answer = QMessageBox.question(
                self,
                "Classificações não salvas",
                "Não foi possível salvar as classificações. Fechar mesmo assim?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return

        if self.image_worker.isRunning() and not self.image_worker.stop():
            event.ignore()
            return
        super().closeEvent(event)

    def _fit_to_screen(self):
        """Abre no tamanho padrão ou, se a tela for menor, maximizada."""
        width, height = self.DEFAULT_SIZE
        available = self.screen().availableGeometry()
        title_bar = 40
        fits = width <= available.width() and height + title_bar <= available.height()
        self.resize(
            min(width, available.width() - 20),
            min(height, available.height() - title_bar - 20),
        )
        if not fits:
            self.setWindowState(self.windowState() | Qt.WindowMaximized)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_density()

    def _apply_density(self):
        height = self.height()
        density = (height < self.COMPACT_BELOW, height >= self.HIDE_LOG_BELOW)
        if density == self.density:
            return
        self.density = density
        compact, show_log = density
        self.controls.set_compact(compact, show_log)
        self.filmstrip.set_compact(compact)

    def changeEvent(self, event):
        if (
            event.type() == QEvent.ActivationChange
            and not self.isActiveWindow()
            and hasattr(self, "held_rating_keys")
        ):
            self._clear_held_rating_keys()
        super().changeEvent(event)

    def handle_preview_resize(self, rect_f):
        ratio = self.devicePixelRatioF()
        target = int(max(rect_f.width(), rect_f.height()) * ratio)
        smallest, largest = self.PREVIEW_LIMIT_RANGE
        self.wanted_preview_limit = max(smallest, min(largest, target))
        self.preview_limit_timer.start()

    def _apply_preview_limit(self):
        # Só cresce: ao diminuir a janela, a prévia maior continua servindo.
        if self.wanted_preview_limit <= self.preview_limit:
            return
        self.preview_limit = self.wanted_preview_limit
        self.image_worker.set_preview_limit(self.preview_limit)
        self.previews_cache.clear()
        self._request_previews()

    def _save_ratings(self):
        self.save_timer.stop()
        try:
            self.controller.save_ratings()
        except OSError as exc:
            self.log(f"⚠️ Não foi possível salvar as classificações: {exc}")
            return False
        return True

    def toggle_panel(self):
        self._set_panel_visible(self.controls.isHidden())

    def _set_panel_visible(self, visible):
        self.controls.setVisible(visible)
        self.btn_toggle_panel.setText("Ocultar painel" if visible else "Mostrar painel")
        self.preview_frame.place_corner_widget()
        self.filmstrip.setFocus()

    def toggle_fullscreen(self):
        entering = not self.isFullScreen()
        if entering:
            self.maximized_before_fullscreen = self.isMaximized()
            self.showFullScreen()
        elif self.maximized_before_fullscreen:
            self.showMaximized()
        else:
            self.showNormal()
        self.exit_fullscreen_shortcut.setEnabled(entering)
        self.btn_fullscreen.setText("Sair da tela cheia" if entering else "Tela cheia")
        self._set_panel_visible(not entering)

    def log(self, text):
        self.controls.log_box.append(text)
        scrollbar = self.controls.log_box.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def select_source_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Selecionar Origem",
            self.current_source_folder,
        )
        if folder:
            self.current_source_folder = folder
            self.controls.input_source.setText(folder)
            self.log(f"📂 Origem definida: {folder}")
            if self.load_images(folder):
                self.settings.setValue("last_source_folder", folder)
                self.settings.sync()
            else:
                self._clear_source_folder()

    def select_dest_base(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Onde salvar (base)",
            self.current_dest_base,
        )
        if folder:
            self.current_dest_base = folder
            self.controls.input_destination.setText(folder)
            self.settings.setValue("last_dest_base", folder)
            self.settings.sync()
            self.log(f"📁 Destino base definido: {folder}")

    def on_include_subfolders_changed(self, checked):
        checked = bool(checked)
        previous = self.include_subfolders
        if checked == previous:
            return

        if self.export_worker is not None and self.export_worker.isRunning():
            self._set_include_subfolders_button(previous)
            QMessageBox.information(
                self,
                "Exportação em andamento",
                "Aguarde a exportação terminar antes de alterar a varredura de pastas.",
            )
            return

        ratings_are_safe = (
            self.controller.rating_store is not None and self._save_ratings()
        )
        if (
            self.current_source_folder
            and self.controller.has_rated_images()
            and not ratings_are_safe
        ):
            answer = QMessageBox.question(
                self,
                "Recarregar pasta?",
                "Alterar esta opção recarregará as imagens e limpará "
                "as classificações atuais. Deseja continuar?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                self._set_include_subfolders_button(previous)
                return

        self.include_subfolders = checked
        self.settings.setValue("include_subfolders", checked)
        self.settings.sync()
        mode = "ativada" if checked else "desativada"
        self.log(f"📂 Inclusão de subpastas {mode}.")

        if self.current_source_folder:
            if not self.load_images(self.current_source_folder):
                self._clear_source_folder()

    def _set_include_subfolders_button(self, checked):
        self.controls.set_include_subfolders_state(checked)

    def restore_saved_folders(self):
        self.include_subfolders = self.settings.value(
            "include_subfolders",
            False,
            type=bool,
        )
        self._set_include_subfolders_button(self.include_subfolders)
        self.restore_saved_dest_base()
        self.restore_saved_source_folder()

    def restore_saved_source_folder(self):
        folder = self.settings.value("last_source_folder", "", type=str)
        if not folder:
            return
        if not os.path.isdir(folder):
            self.log(f"⚠️ Última origem não encontrada: {folder}")
            self._clear_source_folder()
            return

        self.current_source_folder = folder
        self.controls.input_source.setText(folder)
        self.log(f"📂 Origem restaurada: {folder}")
        if not self.load_images(folder):
            self._clear_source_folder()

    def restore_saved_dest_base(self):
        folder = self.settings.value("last_dest_base", "", type=str)
        if not folder:
            return
        if os.path.isdir(folder):
            self.current_dest_base = folder
            self.controls.input_destination.setText(folder)
            self.log(f"📁 Destino base restaurado: {folder}")
        else:
            self.log(f"⚠️ Último destino não encontrado: {folder}")
            self.current_dest_base = ""
            self.controls.input_destination.clear()
            self.settings.remove("last_dest_base")
            self.settings.sync()

    def _clear_source_folder(self):
        self.current_source_folder = ""
        self.controls.input_source.clear()
        self._save_ratings()
        self.controller.clear_images()
        self._reset_images()
        self.update_filter_visuals()
        self.preview_frame.setText("Selecione uma pasta de origem.")
        self.controls.status_label.setText("Aguardando...")
        self.settings.remove("last_source_folder")
        self.settings.sync()

    def _reset_images(self):
        self.image_worker.clear()
        self.filmstrip.clear()
        self.reset_last_rating_tap()
        self._clear_held_rating_keys()
        self.thumbnails_cache.clear()
        self.previews_cache.clear()
        self.failed_paths.clear()
        self.pending_zoom_path = None
        self.preview_frame.clear()
        self.preview_frame.setInfo("")

    def load_images(self, folder):
        self._save_ratings()
        self._reset_images()
        self.preview_frame.setText("Carregando...")

        try:
            image_files = self.controller.load_folder(
                folder,
                include_subfolders=self.include_subfolders,
            )
        except OSError as exc:
            self.controller.clear_images()
            self.update_filter_visuals()
            self.controls.status_label.setText("Erro ao ler pasta.")
            self.log(f"❌ Erro ao ler pasta: {exc}")
            QMessageBox.warning(self, "Ops", f"Não foi possível ler a pasta:\n{exc}")
            return False

        self.controls.status_label.setText(f"{len(image_files)} fotos encontradas.")
        for warning in self.controller.scan_warnings:
            self.log(f"⚠️ Subpasta ignorada: {warning}")
        restored = len(self.controller.selector.get_selected_items())
        if restored:
            self.log(f"⭐ {restored} classificação(ões) recuperada(s).")
        self._fill_filmstrip(image_files)
        if not image_files:
            self.preview_frame.setText("Nenhuma foto nesta pasta.")
        self.progress.setVisible(False)
        self.filmstrip.setFocus()
        self.update_filter_visuals()
        return True

    def _fill_filmstrip(self, paths):
        self.filmstrip.setUpdatesEnabled(False)
        for path in paths:
            if self.include_subfolders and self.current_source_folder:
                label = os.path.relpath(path, self.current_source_folder)
            else:
                label = os.path.basename(path)
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, path)
            self.filmstrip.addItem(item)
        self.filmstrip.setUpdatesEnabled(True)
        if paths:
            self.filmstrip.setCurrentRow(0)
        self.thumbnail_timer.start()

    def _request_thumbnails(self):
        nearby = self.filmstrip.visible_paths(
            self.THUMBNAILS_BEHIND, self.THUMBNAILS_AHEAD
        )
        self.image_worker.request_thumbnails(
            [
                path
                for path in nearby
                if path not in self.thumbnails_cache and path not in self.failed_paths
            ]
        )

    def _request_previews(self):
        current = self.filmstrip.currentItem()
        if current is None:
            return
        row = self.filmstrip.currentRow()
        direction = self.navigation_direction
        items = [current]
        items += self._visible_neighbors(row, direction, self.PREVIEWS_AHEAD)
        items += self._visible_neighbors(row, -direction, 1)
        paths = [item.data(Qt.UserRole) for item in items]
        self.image_worker.request_previews(
            [path for path in paths if path not in self.previews_cache],
            current=paths[0],
        )

    def _visible_neighbors(self, row, direction, limit):
        neighbors = []
        candidate = row + direction
        while 0 <= candidate < self.filmstrip.count() and len(neighbors) < limit:
            item = self.filmstrip.item(candidate)
            if not item.isHidden():
                neighbors.append(item)
            candidate += direction
        return neighbors

    def add_thumbnail(self, path, image):
        if not self.controller.contains_path(path):
            return
        self.thumbnails_cache.put(path, QPixmap.fromImage(image))
        self.filmstrip.viewport().update()

    def on_thumbnail_failed(self, path):
        if self.controller.contains_path(path):
            self.failed_paths.add(path)
            self.filmstrip.viewport().update()

    def _is_current(self, path):
        current = self.filmstrip.currentItem()
        return current is not None and current.data(Qt.UserRole) == path

    def update_preview_slot(self, path, image, limit):
        # Um limite menor vem de um pedido anterior ao aumento da janela.
        if not self.controller.contains_path(path) or limit < self.preview_limit:
            return

        pixmap = QPixmap.fromImage(image)
        self.previews_cache.put(path, pixmap)
        if self._is_current(path) and not self.preview_frame._is_zoomed:
            self.preview_frame.setPixmap(pixmap)

    def on_preview_failed(self, path):
        if self._is_current(path) and not self.preview_frame._is_zoomed:
            self.preview_frame.setText("Não foi possível abrir esta foto.")

    def on_selection_changed(self, current, previous):
        if not current:
            return

        self.pending_zoom_path = None
        self.preview_frame.stop_zoom_mode()
        self.filmstrip.scrollToItem(current, QAbstractItemView.PositionAtCenter)
        if previous is not None:
            moved_back = self.filmstrip.row(current) < self.filmstrip.row(previous)
            self.navigation_direction = -1 if moved_back else 1

        path = current.data(Qt.UserRole)
        pixmap = self.previews_cache.get(path)
        if pixmap is not None:
            self.preview_frame.setPixmap(pixmap)
        else:
            self.preview_frame.clear()
            self.preview_frame.setText("Carregando...")
        self._request_previews()
        self.controls.status_label.setText(f"Vendo: {os.path.basename(path)}")
        self._update_photo_info()

    def _update_photo_info(self):
        current = self.filmstrip.currentItem()
        if current is None or current.isHidden():
            self.preview_frame.setInfo("")
            return

        row = self.filmstrip.currentRow()
        total = self.filmstrip.count()
        position = row + 1
        if self.controller.active_filters:
            visible = [
                index
                for index in range(total)
                if not self.filmstrip.item(index).isHidden()
            ]
            position = visible.index(row) + 1
            total = len(visible)
        rating = self.controller.rating(current.data(Qt.UserRole))
        stars = "★" * rating + "☆" * (5 - rating) if rating else "Sem nota"
        self.preview_frame.setInfo(f"{position} de {total}   {stars}")

    def eventFilter(self, obj, event):
        is_target = obj is self.filmstrip or obj is self.preview_frame
        if not is_target:
            return super().eventFilter(obj, event)

        if event.type() == QEvent.KeyRelease:
            key_text = event.text()
            if key_text in self.RATING_KEYS:
                if not event.isAutoRepeat():
                    self._release_rating_key(self.RATING_KEYS[key_text])
                return True

        if event.type() == QEvent.KeyPress:
            key = event.key()
            if event.text().lower() == "z":
                self.toggle_zoom_logic()
                return True
            if event.text().lower() == "f" and not event.isAutoRepeat():
                self.toggle_fullscreen()
                return True
            if event.text().lower() == "p" and not event.isAutoRepeat():
                self.toggle_panel()
                return True

            if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
                if self.preview_frame._is_zoomed:
                    self.preview_frame.manual_scroll(key)
                    return True

                direction = -1 if key in (Qt.Key_Left, Qt.Key_Up) else 1
                if self.active_sweep_rating is not None:
                    self._prepare_filters_for_sweep(self.active_sweep_rating)
                moved_item = self._move_filmstrip_selection(direction)
                if moved_item is not None and self.active_sweep_rating is not None:
                    self._set_item_rating(moved_item, self.active_sweep_rating)
                return True

            if self.process_rating_key(event):
                return True
        return super().eventFilter(obj, event)

    def process_rating_key(self, event):
        if event.text() not in self.RATING_KEYS:
            return False
        if event.isAutoRepeat():
            return True

        current_item = self.filmstrip.currentItem()
        if not current_item:
            return False

        requested_rating = self.RATING_KEYS[event.text()]
        self._press_rating_key(requested_rating)
        path = current_item.data(Qt.UserRole)
        new_rating = requested_rating
        now = time.monotonic()
        current_rating = self.controller.rating(path)

        if new_rating == 0:
            self.reset_last_rating_tap()
        elif (
            new_rating == current_rating
            and self.is_rating_double_tap(path, new_rating, now)
        ):
            new_rating = 0
            self.reset_last_rating_tap()
        else:
            self.last_rating_tap = {
                "path": path,
                "rating": new_rating,
                "time": now,
            }

        self._set_item_rating(current_item, new_rating)
        return True

    def _set_item_rating(self, item, rating):
        path = item.data(Qt.UserRole)
        had_ratings = self.controller.has_rated_images()
        self.controller.set_rating(path, rating)
        self.save_timer.start()
        self.filmstrip.viewport().update()
        self._update_counts()
        self._update_photo_info()

        if (
            self.controller.active_filters
            and rating not in self.controller.active_filters
        ):
            self.apply_filters()
        if had_ratings != self.controller.has_rated_images():
            self.update_filter_visuals()

    def _press_rating_key(self, rating):
        if rating in self.held_rating_keys:
            self.held_rating_keys.remove(rating)
        self.held_rating_keys.append(rating)
        self.active_sweep_rating = rating

    def _release_rating_key(self, rating):
        if rating in self.held_rating_keys:
            self.held_rating_keys.remove(rating)
        self.active_sweep_rating = (
            self.held_rating_keys[-1] if self.held_rating_keys else None
        )

    def _clear_held_rating_keys(self):
        self.held_rating_keys.clear()
        self.active_sweep_rating = None

    def _prepare_filters_for_sweep(self, rating):
        if self.controller.active_filters and rating not in self.controller.active_filters:
            self.controller.active_filters.clear()
            self.apply_filters()
            self.update_filter_visuals()
            self.log(
                "ℹ️ Filtros removidos para manter a classificação contínua."
            )

    def _move_filmstrip_selection(self, direction):
        neighbors = self._visible_neighbors(
            self.filmstrip.currentRow(), direction, 1
        )
        if not neighbors:
            return None
        self.filmstrip.setCurrentItem(neighbors[0])
        return neighbors[0]

    def is_rating_double_tap(self, path, rating, now):
        return (
            self.last_rating_tap["path"] == path
            and self.last_rating_tap["rating"] == rating
            and now - self.last_rating_tap["time"] <= self.rating_double_tap_seconds
        )

    def reset_last_rating_tap(self):
        self.last_rating_tap = {"path": None, "rating": None, "time": 0.0}

    def toggle_zoom_logic(self):
        item = self.filmstrip.currentItem()
        if not item:
            return

        if self.preview_frame._is_zoomed:
            self.preview_frame.stop_zoom_mode()
            self.pending_zoom_path = None
            self.controls.status_label.setText(
                f"Vendo: {os.path.basename(item.data(Qt.UserRole))}"
            )
            self.filmstrip.setFocus()
            return

        path = item.data(Qt.UserRole)
        self.pending_zoom_path = path
        self.controls.status_label.setText("Carregando zoom em segundo plano...")
        self.image_worker.request_full_resolution(path, self.ZOOM_IMAGE_MAX_BYTES)

    def on_full_resolution_loaded(self, path, image):
        current = self.filmstrip.currentItem()
        if (
            self.pending_zoom_path != path
            or current is None
            or current.data(Qt.UserRole) != path
        ):
            return

        self.pending_zoom_path = None
        self.preview_frame.start_zoom_mode(QPixmap.fromImage(image))
        memory_mb = image.sizeInBytes() / (1024 * 1024)
        self.controls.status_label.setText(
            f"Modo zoom ({memory_mb:.0f} MB): use scroll ou botões"
        )

    def on_full_resolution_failed(self, path, message):
        if self.pending_zoom_path != path:
            return
        self.pending_zoom_path = None
        self.controls.status_label.setText("Erro ao carregar zoom.")
        self.log(f"❌ Zoom: {message}")

    def toggle_filter(self, rating):
        self.controller.toggle_filter(rating)
        self.update_filter_visuals()
        self.apply_filters()

    def toggle_main_filter(self):
        self.controller.toggle_classified_filter()
        self.update_filter_visuals()
        self.apply_filters()

    def update_filter_visuals(self):
        self.controls.filter_bar.update_state(
            self.controller.active_filters,
            self.controller.has_rated_images(),
        )
        self._update_counts()

    def _update_counts(self):
        self.controls.filter_bar.update_counts(self.controller.rating_counts())

    def apply_filters(self):
        for index in range(self.filmstrip.count()):
            item = self.filmstrip.item(index)
            item.setHidden(
                not self.controller.should_show(item.data(Qt.UserRole))
            )

        current = self.filmstrip.currentItem()
        if current is None or current.isHidden():
            self.select_first_visible_item()
        self._update_photo_info()
        self.thumbnail_timer.start()
        self._request_previews()

    def select_first_visible_item(self):
        for index in range(self.filmstrip.count()):
            item = self.filmstrip.item(index)
            if not item.isHidden():
                self.filmstrip.setCurrentItem(item)
                return True
        self.preview_frame.clear()
        self.controls.status_label.setText("Nenhuma foto no filtro atual.")
        return False

    def clear_all_selections(self):
        if self.export_worker is not None and self.export_worker.isRunning():
            QMessageBox.information(
                self,
                "Exportação em andamento",
                "Aguarde a exportação terminar antes de limpar as seleções.",
            )
            return

        had_ratings = self.controller.has_rated_images()
        self.controller.clear_selections()
        self.reset_last_rating_tap()
        self._clear_held_rating_keys()
        self.pending_zoom_path = None
        self.update_filter_visuals()
        self.apply_filters()

        if not had_ratings:
            self.controls.status_label.setText("Nenhuma seleção para limpar.")
            self.log("ℹ️ Nenhuma foto estava classificada.")
            return

        self._save_ratings()
        self.filmstrip.viewport().update()
        self.controls.status_label.setText(
            f"{len(self.controller.image_files)} fotos — seleções limpas."
        )
        self.filmstrip.setFocus()
        self.log("🧹 Todas as classificações foram removidas.")

    def export_files(self):
        if self.export_worker is not None and self.export_worker.isRunning():
            return

        selected_items = self._resolve_export_items()
        if selected_items is None:
            return

        if not self.current_dest_base or not os.path.isdir(self.current_dest_base):
            QMessageBox.warning(self, "Ops", "Selecione uma pasta de saída válida.")
            return

        requested_name = self.controls.input_folder_name.text().strip()
        valid, message = self.controller.validate_folder_name(requested_name)
        if not valid:
            QMessageBox.warning(self, "Nome de pasta inválido", message)
            return

        if not export_service.can_convert_images():
            QMessageBox.critical(
                self,
                "Conversão indisponível",
                "Pillow não está instalado. A exportação JPEG não pode continuar.",
            )
            return

        raw_selected = any(
            os.path.splitext(path)[1].lower() in RAW_EXTENSIONS
            for path in selected_items
        )
        if raw_selected and not export_service.can_convert_raw():
            QMessageBox.critical(
                self,
                "Conversão RAW indisponível",
                "rawpy não está instalado. Instale as dependências antes de converter RAW.",
            )
            return

        if self.settings.value("auto_date", False, type=bool):
            dated_name = self._ask_folder_date(selected_items, requested_name)
            if dated_name is None:
                return
            requested_name = dated_name

        self._continue_export(selected_items, requested_name)

    def _resolve_export_items(self):
        selected_items = self.controller.selected_for_export()
        if selected_items:
            return selected_items

        rated_items = self.controller.selector.get_selected_items()
        if rated_items and self.controller.active_filters:
            QMessageBox.warning(
                self,
                "Nenhuma foto no filtro",
                "Nenhuma foto classificada corresponde ao filtro ativo.",
            )
            return None

        if not self.controller.image_files:
            QMessageBox.warning(
                self,
                "Nenhuma foto",
                "Não há imagens carregadas para exportar.",
            )
            return None

        if not self._ask_export_all():
            return None

        self.log(
            f"📤 Nenhuma foto classificada: exportando todas as "
            f"{len(self.controller.image_files)} imagens."
        )
        return {
            path: 0
            for path in self.controller.image_files
        }

    def _ask_export_all(self):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Nenhuma foto selecionada")
        box.setText("Nenhuma foto foi classificada.")
        box.setInformativeText(
            f"Deseja exportar todas as {len(self.controller.image_files)} "
            "imagens carregadas ou voltar para selecionar as fotos desejadas?"
        )
        export_button = box.addButton(
            "Exportar todas",
            QMessageBox.AcceptRole,
        )
        return_button = box.addButton(
            "Voltar para selecionar",
            QMessageBox.RejectRole,
        )
        box.setDefaultButton(return_button)
        box.setEscapeButton(return_button)
        box.exec()
        return box.clickedButton() is export_button

    def _run_in_background(self, function, message):
        """Espera a função em outra thread, mantendo a janela respondendo."""
        # Sem pai nem deleteLater: o Python é o único dono e a libera ao sair.
        call = BackgroundCall(function)
        self.background_call = call
        dialog = QProgressDialog(message, None, 0, 0, self)
        dialog.setWindowTitle("Preparando exportação")
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(400)
        self.centralWidget().setEnabled(False)
        loop = QEventLoop(self)
        call.finished.connect(loop.quit)
        call.start()
        try:
            loop.exec()
            call.wait()
        finally:
            dialog.close()
            dialog.deleteLater()
            self.centralWidget().setEnabled(True)
            self.background_call = None
        if call.error is not None:
            raise call.error
        return call.result

    def _ask_folder_date(self, selected_items, requested_name):
        ordered_paths = [
            path for path in self.controller.image_files if path in selected_items
        ]
        creation_range = self._run_in_background(
            lambda: self.controller.folder_creation_date_range(ordered_paths),
            "Lendo as datas das fotos...",
        )
        if creation_range is not None:
            oldest_date, newest_date = creation_range
            if oldest_date == newest_date:
                self.log(
                    f"📅 Data de criação usada automaticamente no nome "
                    f"da pasta: {oldest_date.strftime('%d/%m/%Y')}."
                )
            else:
                self.log(
                    f"📅 Intervalo de criação usado automaticamente no nome "
                    f"da pasta: {oldest_date.strftime('%d/%m/%Y')} a "
                    f"{newest_date.strftime('%d/%m/%Y')}."
                )
            return (
                self.controller.folder_date_range_prefix(
                    oldest_date,
                    newest_date,
                )
                + requested_name
            )

        suggestion = self.controller.folder_date_suggestion(ordered_paths)
        dialog = FolderDateDialog(
            len(ordered_paths),
            suggestion=suggestion,
            parent=self,
        )
        if not dialog.exec():
            self.log("⏹️ Exportação cancelada durante a definição da data da pasta.")
            return None

        folder_date = dialog.selected_date()
        self.log(
            f"📅 Data escolhida para o nome da pasta: "
            f"{folder_date.strftime('%d/%m/%Y')}."
        )
        return self.controller.folder_date_prefix(folder_date) + requested_name

    def _continue_export(self, selected_items, requested_name):
        try:
            destination_folder = self.controller.destination_folder(
                self.current_dest_base,
                requested_name,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Destino inválido", str(exc))
            return

        if os.path.exists(destination_folder) and not os.path.isdir(destination_folder):
            QMessageBox.warning(
                self,
                "Destino inválido",
                "Já existe um arquivo com o nome escolhido para a pasta.",
            )
            return

        collision_policy = self.settings.value(
            "collision_policy", "ask", type=str
        )
        jobs = self._prepare_export_jobs(
            selected_items,
            destination_folder,
            collision_policy,
        )
        if jobs is None:
            return
        if not jobs:
            QMessageBox.information(
                self,
                "Nada para exportar",
                "Todos os arquivos foram ignorados pela política de colisão.",
            )
            return

        options = ExportOptions(
            use_resize=self.settings.value("use_resize", False, type=bool),
            resize_value=self.settings.value("resize_value", 1920, type=int),
            use_quality=self.settings.value("use_quality", False, type=bool),
            quality_value=self.settings.value("quality_value", 95, type=int),
            auto_exposure=self.controls.chk_auto_exposure.isChecked(),
            exposure_strength=self.settings.value(
                "exposure_strength", "normal", type=str
            ),
        )

        self.controls.btn_export.setEnabled(False)
        self.controls.btn_clear_selections.setEnabled(False)
        self.controls.btn_cancel_export.setText("Cancelar exportação")
        self.controls.btn_cancel_export.setEnabled(True)
        self.controls.btn_cancel_export.show()
        self.controls.btn_export.hide()
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.log(f"🚀 Exportando {len(jobs)} arquivo(s) JPEG para: {destination_folder}")

        self.export_worker = ExportWorker(jobs, options, self)
        self.export_worker.progress.connect(self.on_export_progress)
        self.export_worker.completed.connect(self.on_export_finished)
        self.export_worker.start()

    def cancel_export(self):
        if self.export_worker is None:
            return
        self.export_worker.request_cancel()
        self.controls.btn_cancel_export.setEnabled(False)
        self.controls.btn_cancel_export.setText("Finalizando os arquivos atuais...")

    def _reset_export_button(self):
        self.controls.btn_export.setEnabled(True)
        self.controls.btn_clear_selections.setEnabled(True)
        self.controls.btn_cancel_export.hide()
        self.controls.btn_export.show()

    def _prepare_export_jobs(self, selected_items, destination_folder, policy):
        jobs = []
        reserved_keys = set()
        ordered_paths = [
            path for path in self.controller.image_files if path in selected_items
        ]

        for source_path in ordered_paths:
            preferred = export_service.jpeg_destination(
                source_path, destination_folder
            )
            internal_collision = (
                export_service.collision_key(preferred) in reserved_keys
            )
            sidecar_exists = (
                export_service.source_sidecar_path(source_path) is not None
                and export_service.destination_sidecar_exists(preferred)
            )
            existing_collision = os.path.exists(preferred) or sidecar_exists

            destination = preferred
            if internal_collision or existing_collision:
                action = policy
                if action == "ask":
                    action = self._ask_collision(
                        source_path,
                        preferred,
                        internal_collision,
                    )
                if action == "cancel":
                    return None
                if action == "skip":
                    self.log(f"⏭️ Ignorado por colisão: {os.path.basename(source_path)}")
                    continue
                if action == "rename" or internal_collision:
                    destination = export_service.unique_destination(
                        preferred,
                        source_path=source_path,
                        reserved_keys=reserved_keys,
                    )

            jobs.append(
                ExportJob(
                    source_path=source_path,
                    destination_path=destination,
                    rating=selected_items[source_path],
                )
            )
            reserved_keys.add(export_service.collision_key(destination))
        return jobs

    def _ask_collision(self, source_path, destination_path, internal_collision):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Arquivo JPEG já existe")
        if internal_collision:
            box.setText(
                f"Mais de uma imagem selecionada geraria "
                f"{os.path.basename(destination_path)}."
            )
            box.setInformativeText(
                "Para não perder nenhuma imagem, renomeie a atual ou ignore-a."
            )
        else:
            box.setText(f"{os.path.basename(destination_path)} já existe no destino.")
            box.setInformativeText("Escolha como tratar esta colisão.")

        rename_button = box.addButton("Renomear", QMessageBox.AcceptRole)
        skip_button = box.addButton("Ignorar", QMessageBox.RejectRole)
        overwrite_button = None
        if not internal_collision:
            overwrite_button = box.addButton("Sobrescrever", QMessageBox.DestructiveRole)
        cancel_button = box.addButton("Cancelar exportação", QMessageBox.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked is rename_button:
            return "rename"
        if clicked is skip_button:
            return "skip"
        if overwrite_button is not None and clicked is overwrite_button:
            return "overwrite"
        if clicked is cancel_button:
            return "cancel"
        return "cancel"

    def on_export_progress(self, completed, total, message):
        self.progress.setMaximum(total)
        self.progress.setValue(completed)
        if message:
            self.log(message)

    def on_export_finished(self, summary):
        self._reset_export_button()
        self.progress.setValue(len(summary.results))

        if summary.cancelled:
            title = "Exportação cancelada"
            message = (
                f"{summary.succeeded} arquivo(s) concluído(s) com segurança antes "
                "do cancelamento."
            )
        elif summary.failed:
            title = "Exportação concluída com falhas"
            message = (
                f"{summary.succeeded} concluído(s), {summary.failed} falha(s) e "
                f"{summary.warning_count} aviso(s). Consulte o histórico."
            )
        else:
            title = "Exportação concluída"
            message = (
                f"{summary.succeeded} arquivo(s) JPEG exportado(s). "
                f"Avisos de metadados: {summary.warning_count}."
            )

        self.log(
            f"✅ Finalizado: {summary.succeeded} sucesso(s), "
            f"{summary.failed} falha(s), {summary.warning_count} aviso(s)."
        )
        QMessageBox.information(self, title, message)
        self.export_worker = None

    def open_settings_dialog(self):
        SettingsDialog(self).exec()
