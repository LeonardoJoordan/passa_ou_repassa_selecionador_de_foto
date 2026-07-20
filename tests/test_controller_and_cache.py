import os
import unittest
import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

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


if __name__ == "__main__":
    unittest.main()
