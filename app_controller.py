import datetime
import os
from pathlib import Path

from formats import SUPPORTED_IMAGE_EXTENSIONS
from selector import ImageSelector


INVALID_FOLDER_CHARS = set('<>:"/\\|?*')
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


class CullingController:
    """Application rules that do not depend on the main window widgets."""

    def __init__(self):
        self.selector = ImageSelector()
        self.image_files = []
        self.image_file_set = set()
        self.active_filters = set()
        self.include_subfolders = False
        self.scan_warnings = []

    def load_folder(self, folder, include_subfolders=False):
        self.scan_warnings = []
        if include_subfolders:
            # Validate the root explicitly; os.walk otherwise suppresses root errors.
            with os.scandir(folder):
                pass

            files = []

            def record_error(error):
                self.scan_warnings.append(str(error))

            for current_folder, subfolders, filenames in os.walk(
                folder,
                topdown=True,
                onerror=record_error,
                followlinks=False,
            ):
                subfolders.sort(key=str.casefold)
                for filename in filenames:
                    if filename.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                        files.append(os.path.join(current_folder, filename))
        else:
            with os.scandir(folder) as entries:
                files = [
                    entry.path
                    for entry in entries
                    if entry.is_file()
                    and entry.name.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS)
                ]

        files.sort(
            key=lambda path: os.path.relpath(path, folder).casefold()
        )

        self.image_files = files
        self.image_file_set = set(files)
        self.include_subfolders = bool(include_subfolders)
        self.selector.clear()
        self.active_filters.clear()
        return list(files)

    def clear_images(self):
        self.image_files = []
        self.image_file_set = set()
        self.clear_selections()
        self.scan_warnings = []

    def clear_selections(self):
        self.selector.clear()
        self.active_filters.clear()

    def contains_path(self, path):
        return path in self.image_file_set

    def rating(self, path):
        return self.selector.get_rating(path)

    def set_rating(self, path, rating):
        self.selector.set_rating(path, rating)

    def toggle_filter(self, rating):
        if rating in self.active_filters:
            self.active_filters.remove(rating)
        else:
            self.active_filters.add(rating)

    def toggle_classified_filter(self):
        if self.active_filters:
            self.active_filters.clear()
            return

        if self.has_rated_images():
            self.active_filters.update({1, 2, 3, 4, 5})

    def has_rated_images(self):
        return self.selector.has_ratings()

    def should_show(self, path):
        return not self.active_filters or self.rating(path) in self.active_filters

    def selected_for_export(self):
        rated = self.selector.get_selected_items()
        if not self.active_filters:
            return rated
        return {
            path: rating
            for path, rating in rated.items()
            if rating in self.active_filters
        }

    @staticmethod
    def folder_date_suggestion(file_paths):
        modification_dates = []
        for path in file_paths:
            try:
                modification_dates.append(
                    datetime.datetime.fromtimestamp(os.path.getmtime(path)).date()
                )
            except (OSError, OverflowError, ValueError):
                continue
        return min(modification_dates) if modification_dates else None

    @staticmethod
    def folder_date_prefix(folder_date):
        return f"{folder_date.strftime('%y.%m.%d')} - "

    @staticmethod
    def validate_folder_name(folder_name):
        name = folder_name.strip()
        if not name:
            return False, "Digite um nome para a pasta."
        if name in {".", ".."}:
            return False, "O nome da pasta não pode ser '.' ou '..'."
        if Path(name).is_absolute():
            return False, "Use somente um nome de pasta, não um caminho absoluto."
        if any(char in INVALID_FOLDER_CHARS or ord(char) < 32 for char in name):
            return False, "O nome contém caracteres inválidos para uma pasta."
        if name.endswith((" ", ".")):
            return False, "O nome da pasta não pode terminar com espaço ou ponto."
        if name.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
            return False, "Esse nome é reservado pelo sistema operacional."
        return True, ""

    @classmethod
    def destination_folder(cls, base_folder, folder_name):
        valid, message = cls.validate_folder_name(folder_name)
        if not valid:
            raise ValueError(message)

        base = Path(base_folder).expanduser().resolve()
        destination = (base / folder_name.strip()).resolve()
        if os.path.commonpath((str(base), str(destination))) != str(base):
            raise ValueError("A pasta final precisa ficar dentro do destino escolhido.")
        return str(destination)
