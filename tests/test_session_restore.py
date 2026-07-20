import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from main_window import CullingApp


class SessionRestoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = TemporaryDirectory()
        settings_path = str(Path(self.temporary.name) / "settings.ini")
        self.window = CullingApp(restore_session=False)
        self.window.settings = QSettings(settings_path, QSettings.IniFormat)

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_existing_source_and_destination_are_restored(self):
        root = Path(self.temporary.name)
        source = root / "source"
        destination = root / "destination"
        source.mkdir()
        destination.mkdir()

        image = QImage(40, 30, QImage.Format_RGB32)
        image.fill(QColor("red"))
        self.assertTrue(image.save(str(source / "photo.jpg")))

        self.window.settings.setValue("last_source_folder", str(source))
        self.window.settings.setValue("last_dest_base", str(destination))
        self.window.restore_saved_folders()

        self.assertEqual(self.window.current_source_folder, str(source))
        self.assertEqual(self.window.current_dest_base, str(destination))
        self.assertEqual(self.window.controls.input_source.text(), str(source))
        self.assertEqual(
            self.window.controls.input_destination.text(),
            str(destination),
        )
        self.assertEqual(
            self.window.controller.image_files,
            [str(source / "photo.jpg")],
        )

    def test_missing_paths_are_removed_and_fields_stay_empty(self):
        root = Path(self.temporary.name)
        missing_source = root / "missing-source"
        missing_destination = root / "missing-destination"
        self.window.settings.setValue("last_source_folder", str(missing_source))
        self.window.settings.setValue("last_dest_base", str(missing_destination))

        self.window.restore_saved_folders()

        self.assertEqual(self.window.current_source_folder, "")
        self.assertEqual(self.window.current_dest_base, "")
        self.assertEqual(self.window.controls.input_source.text(), "")
        self.assertEqual(self.window.controls.input_destination.text(), "")
        self.assertFalse(self.window.settings.contains("last_source_folder"))
        self.assertFalse(self.window.settings.contains("last_dest_base"))

    def test_selected_folders_are_written_to_settings(self):
        root = Path(self.temporary.name)
        source = root / "chosen-source"
        destination = root / "chosen-destination"
        source.mkdir()
        destination.mkdir()

        with patch(
            "main_window.QFileDialog.getExistingDirectory",
            side_effect=(str(source), str(destination)),
        ):
            self.window.select_source_folder()
            self.window.select_dest_base()

        self.assertEqual(
            self.window.settings.value("last_source_folder", type=str),
            str(source),
        )
        self.assertEqual(
            self.window.settings.value("last_dest_base", type=str),
            str(destination),
        )

    def test_recursive_option_is_restored_before_source_scan(self):
        root = Path(self.temporary.name)
        source = root / "source"
        nested = source / "nested"
        nested.mkdir(parents=True)
        (source / "root.jpg").write_bytes(b"root")
        (nested / "nested.jpg").write_bytes(b"nested")

        self.window.settings.setValue("include_subfolders", True)
        self.window.settings.setValue("last_source_folder", str(source))
        self.window.restore_saved_folders()

        self.assertTrue(self.window.include_subfolders)
        self.assertTrue(
            self.window.controls.btn_include_subfolders.isChecked()
        )
        self.assertEqual(
            self.window.controller.image_files,
            [
                str(nested / "nested.jpg"),
                str(source / "root.jpg"),
            ],
        )

    def test_recursive_option_change_is_persisted(self):
        button = self.window.controls.btn_include_subfolders
        original_size = button.size()
        self.assertEqual(button.text(), "Incluir subpastas: desativado")
        self.assertIn("#7f8c8d", button.styleSheet())

        button.setChecked(True)

        self.assertTrue(self.window.include_subfolders)
        self.assertEqual(button.size(), original_size)
        self.assertEqual(button.size().width(), 150)
        self.assertEqual(button.size().height(), 22)
        self.assertEqual(button.text(), "Incluir subpastas: ativado")
        self.assertIn("#3d8b5f", button.styleSheet())
        self.assertIn("font-size: 9px", button.styleSheet())
        layout = self.window.controls.layout()
        item = layout.itemAt(layout.indexOf(button))
        self.assertTrue(item.alignment() & Qt.AlignHCenter)
        self.assertTrue(
            self.window.settings.value(
                "include_subfolders",
                type=bool,
            )
        )

    def test_recursive_change_can_be_cancelled_when_ratings_exist(self):
        source = Path(self.temporary.name) / "source"
        source.mkdir()
        photo = str(source / "photo.jpg")
        Path(photo).write_bytes(b"photo")
        self.window.current_source_folder = str(source)
        self.window.controller.set_rating(photo, 5)

        with patch(
            "main_window.QMessageBox.question",
            return_value=QMessageBox.No,
        ):
            self.window.controls.btn_include_subfolders.setChecked(True)

        self.assertFalse(self.window.include_subfolders)
        self.assertFalse(
            self.window.controls.btn_include_subfolders.isChecked()
        )
        self.assertEqual(self.window.controller.rating(photo), 5)


if __name__ == "__main__":
    unittest.main()
