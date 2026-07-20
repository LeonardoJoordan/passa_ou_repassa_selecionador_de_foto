import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QListWidgetItem

from main_window import CullingApp


class KeyboardSweepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = CullingApp(restore_session=False)
        self.paths = [f"/tmp/photo_{index}.jpg" for index in range(6)]
        self.window.controller.image_files = list(self.paths)
        self.window.controller.image_file_set = set(self.paths)
        for path in self.paths:
            item = QListWidgetItem(os.path.basename(path))
            item.setData(Qt.UserRole, path)
            self.window.filmstrip.addItem(item)
        self.window.filmstrip.setCurrentRow(0)

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def send_key(self, event_type, key, text="", auto_repeat=False):
        event = QKeyEvent(
            event_type,
            key,
            Qt.NoModifier,
            text,
            auto_repeat,
            1,
        )
        QApplication.sendEvent(self.window.filmstrip, event)

    def test_holding_rating_and_repeated_arrow_rates_each_visited_photo(self):
        self.send_key(QEvent.KeyPress, Qt.Key_1, "1")
        self.send_key(QEvent.KeyPress, Qt.Key_Right)
        self.send_key(QEvent.KeyPress, Qt.Key_Right, auto_repeat=True)
        self.send_key(QEvent.KeyPress, Qt.Key_Right, auto_repeat=True)
        self.send_key(QEvent.KeyRelease, Qt.Key_1, "1")

        self.assertEqual(
            [self.window.controller.rating(path) for path in self.paths],
            [1, 1, 1, 1, 0, 0],
        )

        self.send_key(QEvent.KeyPress, Qt.Key_Right)
        self.assertEqual(self.window.filmstrip.currentRow(), 4)
        self.assertEqual(self.window.controller.rating(self.paths[4]), 0)

    def test_zero_can_clear_ratings_while_sweeping(self):
        for path in self.paths[:3]:
            self.window.controller.set_rating(path, 5)

        self.send_key(QEvent.KeyPress, Qt.Key_0, "0")
        self.send_key(QEvent.KeyPress, Qt.Key_Right)
        self.send_key(QEvent.KeyPress, Qt.Key_Right, auto_repeat=True)
        self.send_key(QEvent.KeyRelease, Qt.Key_0, "0")

        self.assertEqual(
            [self.window.controller.rating(path) for path in self.paths[:3]],
            [0, 0, 0],
        )

    def test_incompatible_filter_is_cleared_for_continuous_sweep(self):
        self.window.controller.active_filters.add(5)
        self.window.update_filter_visuals()

        self.send_key(QEvent.KeyPress, Qt.Key_1, "1")
        self.send_key(QEvent.KeyPress, Qt.Key_Right)

        self.assertEqual(self.window.controller.active_filters, set())
        self.assertEqual(self.window.controller.rating(self.paths[1]), 1)


if __name__ == "__main__":
    unittest.main()
