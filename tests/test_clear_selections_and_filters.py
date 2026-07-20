import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QListWidgetItem

from main_window import CullingApp


class ClearSelectionsAndFiltersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = CullingApp(restore_session=False)
        self.paths = [
            "/tmp/photo-one.jpg",
            "/tmp/photo-two.jpg",
            "/tmp/photo-three.jpg",
        ]
        self.window.controller.image_files = list(self.paths)
        self.window.controller.image_file_set = set(self.paths)

        for path in self.paths:
            item = QListWidgetItem(os.path.basename(path))
            item.setData(Qt.UserRole, path)
            self.window.filmstrip.addItem(item)

        self.window.controller.set_rating(self.paths[0], 1)
        self.window.controller.set_rating(self.paths[1], 2)
        self.window.controller.set_rating(self.paths[2], 2)

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def test_rating_filter_limits_visualization_and_export(self):
        self.window.toggle_filter(2)

        self.assertTrue(self.window.filmstrip.item(0).isHidden())
        self.assertFalse(self.window.filmstrip.item(1).isHidden())
        self.assertFalse(self.window.filmstrip.item(2).isHidden())
        self.assertEqual(
            self.window.controller.selected_for_export(),
            {
                self.paths[1]: 2,
                self.paths[2]: 2,
            },
        )
        self.assertEqual(
            self.window._resolve_export_items(),
            {
                self.paths[1]: 2,
                self.paths[2]: 2,
            },
        )

    def test_clear_button_removes_every_rating_and_filter(self):
        self.window.controller.active_filters.add(2)
        self.window.apply_filters()

        with patch.object(self.window.image_worker, "set_paths") as set_paths:
            self.window.clear_all_selections()

        self.assertEqual(
            self.window.controller.selector.get_selected_items(),
            {},
        )
        self.assertEqual(self.window.controller.active_filters, set())
        self.assertEqual(self.window.filmstrip.count(), 0)
        self.assertEqual(
            self.window.controls.filter_bar.main_button.text(),
            "Tudo",
        )
        set_paths.assert_called_once_with(self.paths)

    def test_clear_button_is_compact_centered_and_above_filters(self):
        button = self.window.controls.btn_clear_selections
        layout = self.window.controls.layout()

        self.assertEqual(button.text(), "Limpar seleções")
        self.assertEqual((button.width(), button.height()), (150, 22))
        self.assertLess(
            layout.indexOf(button),
            layout.indexOf(self.window.controls.filter_bar),
        )
        self.assertTrue(
            layout.itemAt(layout.indexOf(button)).alignment() & Qt.AlignHCenter
        )
        self.assertIn(
            "limita a exportação",
            self.window.controls.filter_explanation.text(),
        )


if __name__ == "__main__":
    unittest.main()
