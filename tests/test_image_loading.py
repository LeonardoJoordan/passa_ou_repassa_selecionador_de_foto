import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QApplication

import image_loader
from image_loader import ImageLoaderWorker
from main_window import CullingApp


def wait_until(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return False


class ImageLoadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.folder = Path(self.temporary.name)
        self.window = CullingApp(restore_session=False)
        self.window.show()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self.temporary.cleanup()

    def write_photos(self, count, size=(60, 40)):
        for index in range(count):
            Image.new("RGB", size, (index % 255, 90, 120)).save(
                self.folder / f"{index:04}.jpg"
            )

    def current_path(self):
        return self.window.filmstrip.currentItem().data(Qt.UserRole)

    def test_corrupted_files_do_not_misalign_previews(self):
        self.write_photos(8)
        for name in ("0001.jpg", "0002.jpg", "0003.jpg"):
            (self.folder / name).write_bytes(b"not an image")
        self.window.load_images(str(self.folder))
        self.assertEqual(self.window.filmstrip.count(), 8)

        self.window.filmstrip.setCurrentRow(7)
        self.assertTrue(
            wait_until(lambda: self.window.preview_frame.current_pixmap is not None)
        )
        self.assertTrue(self.current_path().endswith("0007.jpg"))
        self.assertIn(self.current_path(), self.window.previews_cache)

        self.window.filmstrip.setCurrentRow(2)
        self.assertTrue(
            wait_until(
                lambda: "Não foi possível"
                in self.window.preview_frame.text_item.toPlainText()
            )
        )
        self.assertTrue(wait_until(lambda: len(self.window.failed_paths) == 3))

    def test_every_photo_is_listed_and_scrolling_loads_the_end(self):
        self.write_photos(400)
        self.window.load_images(str(self.folder))
        self.assertEqual(self.window.filmstrip.count(), 400)
        last = str(self.folder / "0399.jpg")
        self.assertTrue(wait_until(lambda: len(self.window.thumbnails_cache) > 50))
        self.assertNotIn(last, self.window.thumbnails_cache)

        scrollbar = self.window.filmstrip.horizontalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.assertTrue(wait_until(lambda: last in self.window.thumbnails_cache))

    def test_cached_previews_are_not_decoded_again(self):
        self.write_photos(6)
        decoded = []
        original = ImageLoaderWorker._process

        def record(worker, kind, path, argument):
            if kind == "preview":
                decoded.append((path, argument))
            original(worker, kind, path, argument)

        with patch.object(ImageLoaderWorker, "_process", record):
            self.window.load_images(str(self.folder))
            for row in (1, 2, 3, 4, 5, 4, 3, 2, 1, 0):
                self.window.filmstrip.setCurrentRow(row)
                self.assertTrue(
                    wait_until(lambda: self.current_path() in self.window.previews_cache)
                )
            wait_until(lambda: False, timeout=0.3)
        self.assertEqual(len(decoded), len(set(decoded)))

    def test_neighbors_respect_the_active_filter(self):
        self.write_photos(8)
        self.window.load_images(str(self.folder))
        paths = self.window.controller.image_files
        for row in (0, 5, 7):
            self.window.controller.set_rating(paths[row], 5)
        with patch.object(self.window.image_worker, "request_previews") as request:
            self.window.previews_cache.clear()
            self.window.toggle_filter(5)
        self.assertEqual(
            request.call_args.args[0], [paths[0], paths[5], paths[7]]
        )
        self.assertIn("1 de 3", self.window.preview_frame.info_label.text())

    def test_raw_embedded_jpeg_is_scaled_and_rotated(self):
        cases = ((6, 0, True), (1, 6, True), (6, 6, True), (1, 0, False))
        for orientation, flip, portrait in cases:
            with self.subTest(orientation=orientation, flip=flip):
                exif = Image.Exif()
                exif[274] = orientation
                source = self.folder / "embedded.jpg"
                Image.new("RGB", (1200, 800), "red").save(source, exif=exif)
                formats = SimpleNamespace(JPEG=1, BITMAP=2)
                thumb = SimpleNamespace(format=1, data=source.read_bytes())

                class FakeRaw:
                    sizes = SimpleNamespace(flip=flip)

                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        return False

                    def extract_thumb(self):
                        return thumb

                fake = SimpleNamespace(
                    imread=lambda path: FakeRaw(), ThumbFormat=formats
                )
                with patch.object(image_loader, "rawpy", fake):
                    image = ImageLoaderWorker()._load_scaled("x.NEF", QSize(300, 300))
                self.assertEqual(image.height() > image.width(), portrait)
                self.assertEqual(max(image.width(), image.height()), 300)


if __name__ == "__main__":
    unittest.main()
