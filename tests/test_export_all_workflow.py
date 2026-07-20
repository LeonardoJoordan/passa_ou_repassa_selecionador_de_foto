import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from main_window import CullingApp


class ExportAllWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = CullingApp(restore_session=False)
        self.paths = [
            "/tmp/photo-one.jpg",
            "/tmp/photo-two.NEF",
        ]
        self.window.controller.image_files = list(self.paths)
        self.window.controller.image_file_set = set(self.paths)

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def test_export_all_returns_every_loaded_image_without_new_rating(self):
        with patch.object(self.window, "_ask_export_all", return_value=True):
            selected = self.window._resolve_export_items()

        self.assertEqual(
            selected,
            {
                self.paths[0]: 0,
                self.paths[1]: 0,
            },
        )

    def test_return_to_selection_does_not_start_export(self):
        with patch.object(self.window, "_ask_export_all", return_value=False):
            selected = self.window._resolve_export_items()

        self.assertIsNone(selected)

    def test_filter_without_matching_ratings_does_not_offer_export_all(self):
        self.window.controller.set_rating(self.paths[0], 1)
        self.window.controller.active_filters.add(5)

        with (
            patch.object(self.window, "_ask_export_all") as ask_export_all,
            patch("main_window.QMessageBox.warning") as warning,
        ):
            selected = self.window._resolve_export_items()

        self.assertIsNone(selected)
        ask_export_all.assert_not_called()
        warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
