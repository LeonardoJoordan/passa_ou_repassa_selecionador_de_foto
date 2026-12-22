import datetime
import json
import os
import subprocess
from collections import Counter
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    Image = None

from formats import SUPPORTED_IMAGE_EXTENSIONS
from selector import ImageSelector


INVALID_FOLDER_CHARS = set('<>:"/\\|?*')
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}
EXIF_IFD = 0x8769
EXIF_CAPTURE_DATE_TAGS = (36867, 36868)  # DateTimeOriginal, DateTimeDigitized
EXIF_MODIFIED_DATE_TAG = 306  # Editores a atualizam; só serve como reserva.


class CullingController:
    """Application rules that do not depend on the main window widgets."""

    def __init__(self, rating_store=None):
        self.selector = ImageSelector()
        self.rating_store = rating_store
        self._unsaved_ratings = {}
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
        self._unsaved_ratings.clear()
        if self.rating_store is not None:
            for path, rating in self.rating_store.load(files).items():
                self.selector.set_rating(path, rating)
        return list(files)

    def clear_images(self):
        self.image_files = []
        self.image_file_set = set()
        self.selector.clear()
        self.active_filters.clear()
        self._unsaved_ratings.clear()
        self.scan_warnings = []

    def clear_selections(self):
        for path in self.selector.get_selected_items():
            self._unsaved_ratings[path] = 0
        self.selector.clear()
        self.active_filters.clear()

    def contains_path(self, path):
        return path in self.image_file_set

    def rating(self, path):
        return self.selector.get_rating(path)

    def set_rating(self, path, rating):
        self.selector.set_rating(path, rating)
        self._unsaved_ratings[path] = rating

    def save_ratings(self):
        """Grava as notas pendentes. Lança OSError e as mantém se falhar."""
        if self.rating_store is None or not self._unsaved_ratings:
            return
        self.rating_store.save(self._unsaved_ratings)
        self._unsaved_ratings.clear()

    def rating_counts(self):
        counts = Counter(self.selector.get_selected_items().values())
        counts[0] = max(0, len(self.image_files) - sum(counts.values()))
        return counts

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

    @classmethod
    def folder_creation_date_range(cls, file_paths):
        creation_dates = []
        unresolved_paths = []
        for path in file_paths:
            embedded_date = cls._embedded_creation_date(path)
            if embedded_date is None:
                unresolved_paths.append(path)
            else:
                creation_dates.append(embedded_date)

        exiftool_dates = cls._exiftool_creation_dates(unresolved_paths)
        for path in unresolved_paths:
            creation_date = exiftool_dates.get(cls._normalized_path(path))
            if creation_date is None:
                creation_date = cls._filesystem_creation_date(path)
            if creation_date is not None:
                creation_dates.append(creation_date)
        if not creation_dates:
            return None
        return min(creation_dates), max(creation_dates)

    @classmethod
    def folder_creation_date(cls, file_paths):
        date_range = cls.folder_creation_date_range(file_paths)
        return date_range[0] if date_range is not None else None

    @classmethod
    def file_creation_date(cls, path):
        embedded_date = cls._embedded_creation_date(path)
        if embedded_date is not None:
            return embedded_date

        return cls._filesystem_creation_date(path)

    @staticmethod
    def _filesystem_creation_date(path):
        try:
            stat_result = os.stat(path)
            timestamp = getattr(stat_result, "st_birthtime", None)
            if timestamp is None and os.name == "nt":
                timestamp = stat_result.st_ctime
            if timestamp is not None:
                return datetime.datetime.fromtimestamp(timestamp).date()
        except (OSError, OverflowError, ValueError):
            pass
        return None

    @classmethod
    def _exiftool_creation_dates(cls, file_paths):
        if not file_paths:
            return {}

        try:
            from export_service import find_exiftool

            executable = find_exiftool()
        except ImportError:
            executable = None
        if not executable:
            return {}

        creation_dates = {}
        chunk_size = 100
        for offset in range(0, len(file_paths), chunk_size):
            chunk = file_paths[offset:offset + chunk_size]
            command = [
                executable,
                "-json",
                "-DateTimeOriginal",
                "-CreateDate",
                *(os.fspath(path) for path in chunk),
            ]
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    creationflags=0x08000000 if os.name == "nt" else 0,
                )
                records = json.loads(completed.stdout or "[]")
            except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
                continue

            for record in records:
                source_path = record.get("SourceFile")
                if not source_path:
                    continue
                for field in ("DateTimeOriginal", "CreateDate"):
                    parsed_date = cls._parse_metadata_date(record.get(field))
                    if parsed_date is not None:
                        creation_dates[cls._normalized_path(source_path)] = parsed_date
                        break
        return creation_dates

    @staticmethod
    def _normalized_path(path):
        return os.path.normcase(os.path.abspath(os.fspath(path)))

    @staticmethod
    def _embedded_creation_date(path):
        if Image is None:
            return None

        try:
            with Image.open(path) as image:
                exif = image.getexif()
                capture_ifd = exif.get_ifd(EXIF_IFD)
                candidates = [
                    source.get(tag)
                    for source in (capture_ifd, exif)
                    for tag in EXIF_CAPTURE_DATE_TAGS
                ]
                candidates.append(exif.get(EXIF_MODIFIED_DATE_TAG))
                for value in candidates:
                    parsed_date = CullingController._parse_metadata_date(value)
                    if parsed_date is not None:
                        return parsed_date
        except Exception:
            # Metadados malformados não devem impedir o fallback para mtime.
            return None
        return None

    @staticmethod
    def _parse_metadata_date(value):
        if isinstance(value, bytes):
            value = value.decode("ascii", errors="ignore")
        if not isinstance(value, str):
            return None

        value = value.strip()
        for date_format in ("%Y:%m:%d", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(value[:10], date_format).date()
            except ValueError:
                continue
        return None

    @staticmethod
    def folder_date_prefix(folder_date):
        return CullingController.folder_date_range_prefix(
            folder_date,
            folder_date,
        )

    @staticmethod
    def folder_date_range_prefix(start_date, end_date):
        start_date, end_date = sorted((start_date, end_date))
        start_text = start_date.strftime("%y.%m.%d")
        if start_date == end_date:
            return f"{start_text} - "
        if start_date.year != end_date.year:
            end_text = end_date.strftime("%y.%m.%d")
        elif start_date.month != end_date.month:
            end_text = end_date.strftime("%m.%d")
        else:
            end_text = end_date.strftime("%d")
        return f"{start_text}~{end_text} - "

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
