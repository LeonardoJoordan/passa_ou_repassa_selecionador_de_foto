import datetime
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

from app_controller import CullingController
from cache_utils import ByteSizeLRU


class FakeImage:
    def __init__(self, size):
        self._size = size

    def sizeInBytes(self):
        return self._size


class ControllerAndCacheTests(unittest.TestCase):
    def test_load_folder_accepts_all_configured_raw_extensions(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("a.NEF", "b.CR3", "c.RAF", "ignored.txt"):
                (root / name).write_bytes(b"content")

            controller = CullingController()
            files = controller.load_folder(root)

            self.assertEqual(
                [Path(path).suffix.lower() for path in files],
                [".nef", ".cr3", ".raf"],
            )

    def test_subfolders_are_only_scanned_when_enabled(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            nested = root / "nested" / "deeper"
            nested.mkdir(parents=True)
            (root / "root.jpg").write_bytes(b"root")
            (nested / "nested.NEF").write_bytes(b"nested")
            (root / "looks-like-image.jpg").mkdir()

            controller = CullingController()
            direct_files = controller.load_folder(
                root,
                include_subfolders=False,
            )
            recursive_files = controller.load_folder(
                root,
                include_subfolders=True,
            )

            self.assertEqual(direct_files, [str(root / "root.jpg")])
            self.assertEqual(
                recursive_files,
                [
                    str(nested / "nested.NEF"),
                    str(root / "root.jpg"),
                ],
            )

    def test_folder_validation_blocks_escape_and_reserved_names(self):
        invalid_names = (
            "../outside",
            "/absolute",
            "folder/name",
            "CON",
            "trailing.",
        )
        for name in invalid_names:
            valid, _ = CullingController.validate_folder_name(name)
            self.assertFalse(valid, name)

        valid, _ = CullingController.validate_folder_name("26.07.20 - Evento")
        self.assertTrue(valid)

    def test_destination_remains_inside_base_folder(self):
        with TemporaryDirectory() as temporary:
            destination = CullingController.destination_folder(
                temporary,
                "Evento",
            )
            self.assertEqual(
                os.path.commonpath((temporary, destination)),
                str(Path(temporary).resolve()),
            )

    def test_selected_items_follow_active_filters(self):
        controller = CullingController()
        controller.set_rating("one.jpg", 1)
        controller.set_rating("five.jpg", 5)
        controller.toggle_filter(5)
        self.assertEqual(controller.selected_for_export(), {"five.jpg": 5})

    def test_byte_cache_evicts_by_memory_size(self):
        cache = ByteSizeLRU(100)
        cache.put("first", FakeImage(60))
        cache.put("second", FakeImage(60))
        self.assertNotIn("first", cache)
        self.assertIn("second", cache)
        self.assertEqual(cache.current_bytes, 60)

    def test_folder_date_uses_oldest_modification_as_suggestion(self):
        with TemporaryDirectory() as temporary:
            first = Path(temporary) / "first.jpg"
            second = Path(temporary) / "second.jpg"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            first_timestamp = datetime.datetime(2026, 7, 18, 10, 0).timestamp()
            second_timestamp = datetime.datetime(2026, 7, 20, 10, 0).timestamp()
            os.utime(first, (first_timestamp, first_timestamp))
            os.utime(second, (second_timestamp, second_timestamp))

            suggestion = CullingController.folder_date_suggestion((second, first))

        self.assertEqual(suggestion, datetime.date(2026, 7, 18))
        self.assertEqual(
            CullingController.folder_date_prefix(suggestion),
            "26.07.18 - ",
        )

    def test_folder_date_uses_exif_creation_date_range(self):
        with TemporaryDirectory() as temporary:
            first = Path(temporary) / "first.jpg"
            second = Path(temporary) / "second.jpg"
            self._write_jpeg_with_creation_date(first, "2026:07:18 10:00:00")
            self._write_jpeg_with_creation_date(second, "2026:07:20 10:00:00")

            creation_range = CullingController.folder_creation_date_range(
                (second, first)
            )

        self.assertEqual(
            creation_range,
            (datetime.date(2026, 7, 18), datetime.date(2026, 7, 20)),
        )

    def test_capture_date_wins_over_later_edit_date(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "edited.jpg"
            exif = Image.Exif()
            exif[306] = "2026:12:01 10:00:00"
            Image.new("RGB", (1, 1)).save(path, exif=exif)
            self.assertEqual(
                CullingController.file_creation_date(path),
                datetime.date(2026, 12, 1),
            )

            exif.get_ifd(0x8769)[36867] = "2026:07:18 10:00:00"
            Image.new("RGB", (1, 1)).save(path, exif=exif)
            self.assertEqual(
                CullingController.file_creation_date(path),
                datetime.date(2026, 7, 18),
            )

    def test_missing_creation_metadata_does_not_treat_unix_ctime_as_creation(self):
        with TemporaryDirectory() as temporary:
            image_path = Path(temporary) / "without-exif.jpg"
            Image.new("RGB", (1, 1)).save(image_path)

            with patch("app_controller.os.name", "posix"):
                creation_date = CullingController.file_creation_date(image_path)

        self.assertIsNone(creation_date)

    def test_folder_date_accepts_creation_metadata_read_from_raw(self):
        raw_path = "/photos/event.nef"
        expected = datetime.date(2026, 7, 19)
        normalized_path = CullingController._normalized_path(raw_path)

        with (
            patch.object(
                CullingController,
                "_embedded_creation_date",
                return_value=None,
            ),
            patch.object(
                CullingController,
                "_exiftool_creation_dates",
                return_value={normalized_path: expected},
            ),
        ):
            creation_range = CullingController.folder_creation_date_range((raw_path,))

        self.assertEqual(creation_range, (expected, expected))

    def test_folder_date_range_prefix_compacts_repeated_date_parts(self):
        cases = (
            (
                datetime.date(2026, 7, 20),
                datetime.date(2026, 7, 20),
                "26.07.20 - ",
            ),
            (
                datetime.date(2026, 7, 20),
                datetime.date(2026, 7, 21),
                "26.07.20~21 - ",
            ),
            (
                datetime.date(2026, 6, 25),
                datetime.date(2026, 7, 5),
                "26.06.25~07.05 - ",
            ),
            (
                datetime.date(2025, 12, 31),
                datetime.date(2026, 1, 2),
                "25.12.31~26.01.02 - ",
            ),
        )

        for start_date, end_date, expected in cases:
            with self.subTest(start_date=start_date, end_date=end_date):
                self.assertEqual(
                    CullingController.folder_date_range_prefix(
                        start_date,
                        end_date,
                    ),
                    expected,
                )

    @staticmethod
    def _write_jpeg_with_creation_date(path, value):
        exif = Image.Exif()
        exif[36867] = value
        Image.new("RGB", (1, 1)).save(path, exif=exif)


if __name__ == "__main__":
    unittest.main()
