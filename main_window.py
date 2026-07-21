import os
import time

from PySide6.QtCore import QEvent, QSettings, QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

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
)
from workers import ExportWorker


class CullingApp(QMainWindow):
    RATING_KEYS = {"1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "0": 0}
    THUMBNAIL_CACHE_BYTES = 96 * 1024 * 1024
    PREVIEW_CACHE_BYTES = 256 * 1024 * 1024
    ZOOM_IMAGE_MAX_BYTES = 256 * 1024 * 1024

    def __init__(self, restore_session=True):
        super().__init__()
        self.setWindowTitle("Selecionador de Fotos - v1.1")
        self.resize(1100, 750)
        self.setStyleSheet("background-color: #1e1e1e; color: #ecf0f1;")

        self.settings = QSettings("LeonardoSoft", "SelecionadorFotos")
        self.controller = CullingController()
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
        self.last_preview_limit = None
        self.export_worker = None

        self._build_interface()
        self._connect_signals()
        self._start_image_worker()
        if restore_session:
            self.restore_saved_folders()
        self.update_filter_visuals()

    def _build_interface(self):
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
        self.preview_frame.setMinimumSize(500, 400)
        self.controls = ExportControlsPanel()
        self.controls.set_include_subfolders_state(self.include_subfolders)

        top_layout.addWidget(self.preview_frame, 1)
        top_layout.addWidget(self.controls)

        self.filmstrip = PhotoFilmstrip()
        self.filmstrip.setToolTip(
            "Segure uma nota de 0 a 5 e uma seta para classificar várias fotos rapidamente."
        )
        self.filmstrip.installEventFilter(self)
        self.preview_frame.installEventFilter(self)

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
        self.filmstrip.currentItemChanged.connect(self.on_selection_changed)
        self.preview_frame.signals.max_size_changed.connect(self.handle_preview_resize)

    def _start_image_worker(self):
        self.image_worker = ImageLoaderWorker()
        self.image_worker.signals.thumbnail_loaded.connect(self.add_thumbnail)
        self.image_worker.signals.preview_loaded.connect(self.update_preview_slot)
        self.image_worker.signals.full_resolution_loaded.connect(
            self.on_full_resolution_loaded
        )
        self.image_worker.signals.full_resolution_failed.connect(
            self.on_full_resolution_failed
        )
        self.image_worker.start()

    def closeEvent(self, event):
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

        if self.image_worker.isRunning() and not self.image_worker.stop():
            event.ignore()
            return
        super().closeEvent(event)

    def changeEvent(self, event):
        if (
            event.type() == QEvent.ActivationChange
            and not self.isActiveWindow()
            and hasattr(self, "held_rating_keys")
        ):
            self._clear_held_rating_keys()
        super().changeEvent(event)

    def handle_preview_resize(self, rect_f):
        target = max(int(rect_f.width()), int(rect_f.height()))
        final_size = max(400, min(1920, target))
        if final_size == self.last_preview_limit:
            return
        self.last_preview_limit = final_size
        self.image_worker.set_max_preview_size(QSize(final_size, final_size))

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

        if self.current_source_folder and self.controller.has_rated_images():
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
        self.controller.clear_images()
        self.image_worker.set_paths([])
        self.filmstrip.clear()
        self.thumbnails_cache.clear()
        self.previews_cache.clear()
        self.preview_frame.clear()
        self.preview_frame.setText("Selecione uma pasta de origem.")
        self.controls.status_label.setText("Aguardando...")
        self.settings.remove("last_source_folder")
        self.settings.sync()

    def load_images(self, folder):
        self.filmstrip.clear()
        self.reset_last_rating_tap()
        self._clear_held_rating_keys()
        self.thumbnails_cache.clear()
        self.previews_cache.clear()
        self.pending_zoom_path = None
        self.preview_frame.clear()
        self.preview_frame.setText("Carregando...")

        try:
            image_files = self.controller.load_folder(
                folder,
                include_subfolders=self.include_subfolders,
            )
        except OSError as exc:
            self.controller.clear_images()
            self.image_worker.set_paths([])
            self.controls.status_label.setText("Erro ao ler pasta.")
            self.log(f"❌ Erro ao ler pasta: {exc}")
            QMessageBox.warning(self, "Ops", f"Não foi possível ler a pasta:\n{exc}")
            return False

        self.controls.status_label.setText(f"{len(image_files)} fotos encontradas.")
        for warning in self.controller.scan_warnings:
            self.log(f"⚠️ Subpasta ignorada: {warning}")
        self.image_worker.set_paths(image_files)
        self.progress.setVisible(False)
        self.filmstrip.setFocus()
        self.update_filter_visuals()
        return True

    def add_thumbnail(self, path, image):
        if not self.controller.contains_path(path):
            return

        pixmap = QPixmap.fromImage(image)
        self.thumbnails_cache.put(path, pixmap)
        rating = self.controller.rating(path)
        display_pixmap = self.controller.selector.apply_overlay(pixmap, rating)

        if self.include_subfolders and self.current_source_folder:
            item_label = os.path.relpath(path, self.current_source_folder)
        else:
            item_label = os.path.basename(path)
        item = QListWidgetItem(item_label)
        item.setIcon(QIcon(display_pixmap))
        item.setData(Qt.UserRole, path)
        item.setHidden(not self.controller.should_show(path))
        self.filmstrip.addItem(item)

        if self.filmstrip.currentItem() is None and not item.isHidden():
            self.filmstrip.setCurrentItem(item)
            self.filmstrip.setFocus()

    def update_preview_slot(self, path, image):
        if not self.controller.contains_path(path):
            return

        pixmap = QPixmap.fromImage(image)
        self.previews_cache.put(path, pixmap)
        current = self.filmstrip.currentItem()
        if (
            current
            and current.data(Qt.UserRole) == path
            and not self.preview_frame._is_zoomed
        ):
            self.preview_frame.setPixmap(pixmap)
            self.preview_frame.setText("")

    def on_selection_changed(self, current, previous):
        if not current:
            return

        self.pending_zoom_path = None
        self.preview_frame.stop_zoom_mode()
        self.filmstrip.scrollToItem(current, QAbstractItemView.PositionAtCenter)

        path = current.data(Qt.UserRole)
        self.image_worker.update_position(self.filmstrip.row(current))
        pixmap = self.previews_cache.get(path)
        if pixmap is not None:
            self.preview_frame.setPixmap(pixmap)
        else:
            self.preview_frame.clear()
            self.preview_frame.setText("Carregando...")
        self.controls.status_label.setText(f"Vendo: {os.path.basename(path)}")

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
        clean_pixmap = self.thumbnails_cache.get(path)
        if clean_pixmap is not None:
            item.setIcon(
                QIcon(self.controller.selector.apply_overlay(clean_pixmap, rating))
            )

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
        count = self.filmstrip.count()
        if count == 0:
            return None

        row = self.filmstrip.currentRow()
        candidate = row + direction
        while 0 <= candidate < count:
            item = self.filmstrip.item(candidate)
            if not item.isHidden():
                self.filmstrip.setCurrentItem(item)
                return item
            candidate += direction
        return None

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

    def apply_filters(self):
        for index in range(self.filmstrip.count()):
            item = self.filmstrip.item(index)
            item.setHidden(
                not self.controller.should_show(item.data(Qt.UserRole))
            )

        current = self.filmstrip.currentItem()
        if current is None or current.isHidden():
            self.select_first_visible_item()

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
        image_paths = list(self.controller.image_files)
        self.controller.clear_selections()
        self.reset_last_rating_tap()
        self._clear_held_rating_keys()
        self.pending_zoom_path = None
        self.update_filter_visuals()

        if not had_ratings:
            self.apply_filters()
            self.controls.status_label.setText("Nenhuma seleção para limpar.")
            self.log("ℹ️ Nenhuma foto estava classificada.")
            return

        # Recarregar as miniaturas garante que nenhum selo de nota permaneça
        # desenhado, inclusive quando a imagem original saiu do cache.
        self.filmstrip.clear()
        self.thumbnails_cache.clear()
        self.previews_cache.clear()
        self.preview_frame.clear()
        self.preview_frame.setText("Carregando...")
        self.image_worker.set_paths(image_paths)
        self.progress.setVisible(False)
        self.controls.status_label.setText(
            f"{len(image_paths)} fotos — seleções limpas."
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

    def _ask_folder_date(self, selected_items, requested_name):
        ordered_paths = [
            path for path in self.controller.image_files if path in selected_items
        ]
        creation_range = self.controller.folder_creation_date_range(ordered_paths)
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
        )

        self.controls.btn_export.setEnabled(False)
        self.controls.btn_clear_selections.setEnabled(False)
        self.controls.btn_export.setText("⏳ CONVERTENDO PARA JPEG...")
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.log(f"🚀 Exportando {len(jobs)} arquivo(s) JPEG para: {destination_folder}")

        self.export_worker = ExportWorker(jobs, options, self)
        self.export_worker.progress.connect(self.on_export_progress)
        self.export_worker.completed.connect(self.on_export_finished)
        self.export_worker.start()

    def _reset_export_button(self):
        self.controls.btn_export.setEnabled(True)
        self.controls.btn_clear_selections.setEnabled(True)
        self.controls.btn_export.setText("🚀 CONVERTER E EXPORTAR JPEG")

    def _prepare_export_jobs(self, selected_items, destination_folder, policy):
        jobs = []
        reserved = []
        ordered_paths = [
            path for path in self.controller.image_files if path in selected_items
        ]

        for source_path in ordered_paths:
            preferred = export_service.jpeg_destination(
                source_path, destination_folder
            )
            internal_collision = export_service.collision_key(preferred) in {
                export_service.collision_key(path) for path in reserved
            }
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
                        reserved,
                        source_path=source_path,
                    )

            jobs.append(
                ExportJob(
                    source_path=source_path,
                    destination_path=destination,
                    rating=selected_items[source_path],
                )
            )
            reserved.append(destination)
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
