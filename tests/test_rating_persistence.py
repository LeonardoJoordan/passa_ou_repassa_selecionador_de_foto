import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from main_window import CullingApp
from rating_store import RatingStore


class RatingPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = TemporaryDirectory()
        root = Path(self.temporary.name)
        self.photos = root / "photos"
        (self.photos / "nested").mkdir(parents=True)
        self.first = self.photos / "a.jpg"
        self.second = self.photos / "b.jpg"
        self.nested = self.photos / "nested" / "c.jpg"
        for path in (self.first, self.second, self.nested):
            path.write_bytes(path.name.encode() * 10)
        self.store = RatingStore(root / "data")

    def tearDown(self):
        self.temporary.cleanup()

    def paths(self):
        return [str(self.first), str(self.second), str(self.nested)]

    def open_window(self):
        window = CullingApp(restore_session=False, rating_store=self.store)
        window.settings = QSettings(
            str(Path(self.temporary.name) / "settings.ini"), QSettings.IniFormat
        )
        window.current_source_folder = str(self.photos)
        window.load_images(str(self.photos))
        return window

    def test_ratings_survive_closing_the_window(self):
        window = self.open_window()
        window._set_item_rating(window.filmstrip.item(1), 4)
        window.close()

        reopened = self.open_window()
        self.assertEqual(reopened.controller.rating(str(self.second)), 4)
        reopened.clear_all_selections()
        reopened.close()
        self.assertEqual(self.store.load(self.paths()), {})

    def test_changing_subfolders_keeps_ratings_without_asking(self):
        window = self.open_window()
        window._set_item_rating(window.filmstrip.item(0), 5)
        with patch("main_window.QMessageBox.question") as question:
            window.on_include_subfolders_changed(True)
        question.assert_not_called()
        self.assertEqual(len(window.controller.image_files), 3)
        self.assertEqual(window.controller.rating(str(self.first)), 5)
        window.close()

    def test_reused_camera_name_does_not_inherit_rating(self):
        self.store.save({str(self.first): 5})
        self.first.write_bytes(b"another photo with the same name")
        self.assertEqual(self.store.load(self.paths()), {})

    def test_partial_save_keeps_other_entries(self):
        self.store.save({str(self.first): 1, str(self.second): 2})
        self.store.save({str(self.first): 0, str(self.nested): 3})
        self.assertEqual(
            self.store.load(self.paths()),
            {str(self.second): 2, str(self.nested): 3},
        )

    def test_damaged_file_is_ignored(self):
        self.store.save({str(self.first): 1})
        for path in self.store.directory.iterdir():
            path.write_text("{broken")
        self.assertEqual(self.store.load(self.paths()), {})

    def test_failed_save_keeps_changes_pending(self):
        window = self.open_window()
        window._set_item_rating(window.filmstrip.item(0), 3)
        with patch.object(self.store, "save", side_effect=PermissionError("no")):
            self.assertFalse(window._save_ratings())
        self.assertTrue(window._save_ratings())
        self.assertEqual(self.store.load(self.paths()), {str(self.first): 3})
        window.close()


if __name__ == "__main__":
    unittest.main()
