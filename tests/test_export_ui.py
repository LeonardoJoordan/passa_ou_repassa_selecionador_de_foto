import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from main_window import CullingApp


class ExportUiTests(unittest.TestCase):
    def test_export_runs_from_the_window_and_restores_the_buttons(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "in").mkdir()
            for name in ("a.jpg", "b.jpg"):
                Image.new("RGB", (30, 20), "red").save(root / "in" / name)

            window = CullingApp(restore_session=False)
            window.settings = QSettings(str(root / "s.ini"), QSettings.IniFormat)
            window.load_images(str(root / "in"))
            window.current_dest_base = str(root)
            window.controls.input_folder_name.setText("out")
            window._set_item_rating(window.filmstrip.item(1), 5)

            with patch("main_window.QMessageBox.information") as finished:
                window.export_files()
                self.assertFalse(window.controls.btn_cancel_export.isHidden())
                self.assertTrue(window.controls.btn_export.isHidden())
                deadline = time.monotonic() + 15
                while not finished.called and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(0.005)

            finished.assert_called_once()
            self.assertEqual(
                [path.name for path in (root / "out").iterdir()], ["b.jpeg"]
            )
            self.assertTrue(window.controls.btn_cancel_export.isHidden())
            self.assertFalse(window.controls.btn_export.isHidden())
            window.close()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
