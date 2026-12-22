import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from main_window import CullingApp


class SmallScreenTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.window = CullingApp(restore_session=False)
        self.window.setWindowState(Qt.WindowNoState)
        self.window.show()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def _resize(self, width, height):
        self.window.resize(width, height)
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(
            (self.window.width(), self.window.height()), (width, height)
        )

    def _export_button_is_inside_the_window(self):
        button = self.window.controls.btn_export
        bottom = button.mapTo(self.window, button.rect().bottomLeft()).y()
        return button.isVisible() and bottom < self.window.height()

    def test_window_fits_small_screens_with_export_always_visible(self):
        for size in ((1366, 695), (1280, 645), (1024, 540), (800, 480)):
            with self.subTest(size=size):
                self._resize(*size)
                self.assertTrue(self._export_button_is_inside_the_window())

    def test_everything_returns_when_there_is_room_again(self):
        controls = self.window.controls
        self._resize(1024, 540)
        self.assertFalse(controls.log_box.isVisible())
        self.assertFalse(controls.filter_explanation.isVisible())
        self._resize(1100, 900)
        self.assertTrue(controls.log_box.isVisible())
        self.assertTrue(controls.filter_explanation.isVisible())
        self.assertFalse(controls.options_area.verticalScrollBar().isVisible())
        self.assertEqual(self.window.filmstrip.height(), 166)


if __name__ == "__main__":
    unittest.main()
