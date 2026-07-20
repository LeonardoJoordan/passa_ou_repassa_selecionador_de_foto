import os
import sys

# Keep Qt image-format warnings quiet before QApplication is created.
os.environ.setdefault("QT_LOGGING_RULES", "qt.imageformats.tiff.warning=false")

from PySide6.QtWidgets import QApplication

from main_window import CullingApp


def main():
    app = QApplication(sys.argv)
    window = CullingApp()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
