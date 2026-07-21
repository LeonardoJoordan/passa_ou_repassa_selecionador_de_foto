import datetime
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from main_window import CullingApp
from ui_components import FolderDateDialog


class FolderDateWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = CullingApp(restore_session=False)

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def test_dialog_starts_with_modification_date_suggestion(self):
        dialog = FolderDateDialog(
            12,
            suggestion=datetime.date(2025, 4, 9),
        )
        self.assertEqual(dialog.selected_date(), datetime.date(2025, 4, 9))
        dialog.close()

    def test_workflow_asks_once_and_returns_single_date_prefix(self):
        with TemporaryDirectory() as temporary:
            paths = [
                str(Path(temporary) / "one.jpg"),
                str(Path(temporary) / "two.jpg"),
            ]
            for path in paths:
                Path(path).write_bytes(b"photo")
            self.window.controller.image_files = paths
            selected = {paths[0]: 1, paths[1]: 1}

            class FakeDialog:
                calls = 0

                def __init__(self, file_count, suggestion=None, parent=None):
                    self.file_count = file_count
                    FakeDialog.calls += 1

                def exec(self):
                    return 1

                def selected_date(self):
                    return datetime.date(2025, 4, 9)

            with (
                patch.object(
                    self.window.controller,
                    "folder_creation_date_range",
                    return_value=None,
                ),
                patch("main_window.FolderDateDialog", FakeDialog),
            ):
                result = self.window._ask_folder_date(selected, "Evento")

        self.assertEqual(FakeDialog.calls, 1)
        self.assertEqual(result, "25.04.09 - Evento")

    def test_workflow_uses_creation_date_without_opening_dialog(self):
        selected = {"one.jpg": 1, "two.jpg": 1}
        self.window.controller.image_files = list(selected)

        with (
            patch.object(
                self.window.controller,
                "folder_creation_date_range",
                return_value=(
                    datetime.date(2025, 4, 9),
                    datetime.date(2025, 4, 9),
                ),
            ),
            patch("main_window.FolderDateDialog") as dialog,
        ):
            result = self.window._ask_folder_date(selected, "Evento")

        dialog.assert_not_called()
        self.assertEqual(result, "25.04.09 - Evento")

    def test_workflow_uses_compact_creation_date_range(self):
        selected = {"one.jpg": 1, "two.jpg": 1}
        self.window.controller.image_files = list(selected)

        with (
            patch.object(
                self.window.controller,
                "folder_creation_date_range",
                return_value=(
                    datetime.date(2026, 6, 25),
                    datetime.date(2026, 7, 5),
                ),
            ),
            patch("main_window.FolderDateDialog") as dialog,
        ):
            result = self.window._ask_folder_date(selected, "Evento")

        dialog.assert_not_called()
        self.assertEqual(result, "26.06.25~07.05 - Evento")


if __name__ == "__main__":
    unittest.main()
