import math
import os
import threading
import time

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QSize, Qt, Signal, Slot
from PySide6.QtGui import QImage, QImageIOHandler, QImageReader, QTransform

from formats import RAW_EXTENSIONS

try:
    import rawpy
except ImportError:
    rawpy = None


# LibRaw: 3 = 180°, 5 = 90° anti-horário, 6 = 90° horário.
RAW_FLIP_DEGREES = {3: 180, 5: 270, 6: 90}


class LoaderSignals(QObject):
    # Sinais para comunicar com a interface (Main Thread)
    thumbnail_loaded = Signal(str, QImage)
    thumbnail_failed = Signal(str)
    preview_loaded = Signal(str, QImage, int)  # caminho, imagem, limite em px
    preview_failed = Signal(str)
    full_resolution_loaded = Signal(str, QImage)
    full_resolution_failed = Signal(str, str)
    job_finished = Signal(object)

    def __init__(self, on_job_finished):
        super().__init__()
        self._on_job_finished = on_job_finished
        self.job_finished.connect(self._release_job)

    @Slot(object)
    def _release_job(self, job):
        self._on_job_finished(job)


class ImageLoaderWorker:
    """Decodifica imagens em algumas threads, sempre pela maior prioridade.

    Ordem: prévia atual, zoom, prévias vizinhas e miniaturas. Cada pedido
    substitui o anterior do mesmo tipo, então navegar rápido não acumula fila.
    A primeira thread nunca pega miniaturas, para a foto atual não esperar.
    """

    THUMB_SIZE = QSize(160, 120)

    def __init__(self, thread_count=None):
        self.signals = LoaderSignals(self._release_job)
        self.thread_count = thread_count or max(2, min(4, os.cpu_count() or 1))
        self.preview_limit = 720
        self._condition = threading.Condition()
        self._threads = []
        self._running = False
        self._previews = []
        self._current_preview = None
        self._thumbnails = []
        self._zoom = None
        self._active = set()
        self._generation = 0  # Distingue pedidos de antes e depois de clear().
        self._raw_warning_shown = False

    # --- CONTROLE (chamado pela interface) ---

    def start(self):
        self._running = True
        self._threads = [
            threading.Thread(
                target=self._run,
                args=(number > 0,),
                name=f"image-loader-{number}",
                daemon=True,
            )
            for number in range(self.thread_count)
        ]
        for thread in self._threads:
            thread.start()

    def isRunning(self):
        return any(thread.is_alive() for thread in self._threads)

    def stop(self, timeout=5.0):
        with self._condition:
            self._running = False
            self._condition.notify_all()
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        return not self.isRunning()

    def clear(self):
        with self._condition:
            self._previews = []
            self._thumbnails = []
            self._zoom = None
            self._generation += 1

    def set_preview_limit(self, limit):
        with self._condition:
            self.preview_limit = int(limit)

    def request_previews(self, paths, current=None):
        with self._condition:
            self._previews = list(paths)
            self._current_preview = current
            self._condition.notify_all()

    def request_thumbnails(self, paths):
        with self._condition:
            self._thumbnails = list(reversed(paths))  # pop() do fim é O(1)
            self._condition.notify_all()

    def request_full_resolution(self, path, max_bytes):
        with self._condition:
            self._zoom = (path, max(16 * 1024 * 1024, int(max_bytes)))
            self._condition.notify_all()

    # --- THREADS ---

    def _next_job(self, allow_thumbnails):
        """Escolhe o próximo trabalho. Exige o lock."""
        if self._previews and self._previews[0] == self._current_preview:
            job = self._next_preview()
            if job:
                return job
        if self._zoom is not None:
            path, max_bytes = self._zoom
            self._zoom = None
            return ("zoom", path, max_bytes, self._generation)
        job = self._next_preview()
        if job:
            return job
        while allow_thumbnails and self._thumbnails:
            job = ("thumbnail", self._thumbnails.pop(), 0, self._generation)
            if job not in self._active:
                return job
        return None

    def _next_preview(self):
        while self._previews:
            path = self._previews.pop(0)
            job = ("preview", path, self.preview_limit, self._generation)
            if job not in self._active:
                return job
        return None

    def _run(self, allow_thumbnails):
        while True:
            with self._condition:
                job = None
                while self._running:
                    job = self._next_job(allow_thumbnails)
                    if job is not None:
                        break
                    self._condition.wait()
                if not self._running:
                    return
                self._active.add(job)
            try:
                self._process(*job[:3])
            finally:
                # Emitido depois do resultado: a interface libera o trabalho só
                # quando já guardou a imagem, sem brecha para repetir o pedido.
                self.signals.job_finished.emit(job)

    def _release_job(self, job):
        kind, path, limit, generation = job
        with self._condition:
            self._active.discard(job)
            if generation != self._generation:
                return
            # Um pedido feito durante a decodificação já foi atendido por ela.
            if kind == "thumbnail" and path in self._thumbnails:
                self._thumbnails.remove(path)
            elif (
                kind == "preview"
                and limit == self.preview_limit
                and path in self._previews
            ):
                self._previews.remove(path)

    def _process(self, kind, path, argument):
        if kind == "zoom":
            self._load_full_resolution(path, argument)
            return

        is_preview = kind == "preview"
        size = QSize(argument, argument) if is_preview else self.THUMB_SIZE
        try:
            image = self._load_scaled(path, size)
        except Exception as exc:
            print(f"Erro ao ler {path}: {exc}")
            image = None

        failed = image is None or image.isNull()
        if is_preview:
            if failed:
                self.signals.preview_failed.emit(path)
            else:
                self.signals.preview_loaded.emit(path, image, argument)
        elif failed:
            self.signals.thumbnail_failed.emit(path)
        else:
            self.signals.thumbnail_loaded.emit(path, image)

    # --- DECODIFICAÇÃO ---

    def _load_scaled(self, path, size):
        if path.lower().endswith(RAW_EXTENSIONS):
            image = self._load_raw_embedded(path, size)
            if image is not None and not image.isNull():
                return image
        return self._read_scaled(QImageReader(path), size)

    def _read_scaled(self, reader, size):
        """Reduz durante a decodificação, muito mais rápido que depois dela."""
        reader.setAutoTransform(True)
        original = reader.size()
        if original.isValid():
            swaps_sides = bool(
                reader.transformation().value
                & QImageIOHandler.Transformation.TransformationRotate90.value
            )
            # A redução é aplicada antes da rotação EXIF.
            limit = size.transposed() if swaps_sides else size
            reader.setScaledSize(self._fit(original, limit))
        return reader.read()

    def _load_raw_embedded(self, path, size):
        """Usa o JPEG embutido no RAW, sem revelar o arquivo."""
        if rawpy is None:
            if not self._raw_warning_shown:
                print("Aviso: rawpy não está instalado; arquivos RAW não terão preview dedicado.")
                self._raw_warning_shown = True
            return None

        try:
            with rawpy.imread(path) as raw:
                flip = raw.sizes.flip
                thumb = raw.extract_thumb()
        except Exception as exc:
            print(f"Erro ao ler RAW {path}: {exc}")
            return None

        rotated = False
        if thumb.format == rawpy.ThumbFormat.JPEG:
            data = QByteArray(thumb.data)
            buffer = QBuffer(data)
            buffer.open(QIODevice.ReadOnly)
            reader = QImageReader(buffer, b"jpeg")
            image = self._read_scaled(reader, size)
            rotated = (
                reader.transformation()
                != QImageIOHandler.Transformation.TransformationNone
            )
        elif thumb.format == rawpy.ThumbFormat.BITMAP:
            height, width = thumb.data.shape[:2]
            image = QImage(
                thumb.data.data,
                width,
                height,
                int(thumb.data.strides[0]),
                QImage.Format_Grayscale8 if thumb.data.ndim == 2 else QImage.Format_RGB888,
            ).copy()
        else:
            return None

        if image.isNull():
            return image
        # Sem orientação no JPEG embutido, vale a do próprio RAW. Uma imagem já
        # em pé com giro de 90° indica que a câmera a gravou girada.
        already_upright = flip in (5, 6) and image.height() > image.width()
        if not rotated and not already_upright and flip in RAW_FLIP_DEGREES:
            image = image.transformed(QTransform().rotate(RAW_FLIP_DEGREES[flip]))
        if image.width() > size.width() or image.height() > size.height():
            image = image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return image

    @staticmethod
    def _fit(current, maximum):
        """Tamanho proporcional dentro do limite, sem nunca ampliar."""
        width, height = current.width(), current.height()
        if width <= 0 or height <= 0:
            return maximum
        ratio = min(1.0, maximum.width() / width, maximum.height() / height)
        return QSize(max(1, int(width * ratio)), max(1, int(height * ratio)))

    def _load_full_resolution(self, path, max_bytes):
        """Load the zoom image in this worker and cap its decoded memory."""
        try:
            img = None
            if path.lower().endswith(RAW_EXTENSIONS):
                img = self._decode_raw_for_zoom(path, max_bytes)

            if img is None:
                reader = QImageReader(path)
                reader.setAutoTransform(True)
                original_size = reader.size()
                estimated_bytes = (
                    max(0, original_size.width())
                    * max(0, original_size.height())
                    * 4
                )
                if estimated_bytes > max_bytes and estimated_bytes > 0:
                    scale = math.sqrt(max_bytes / float(estimated_bytes))
                    reader.setScaledSize(
                        QSize(
                            max(1, int(original_size.width() * scale)),
                            max(1, int(original_size.height() * scale)),
                        )
                    )
                img_data = reader.read()
                if not img_data.isNull():
                    img = img_data

            if img is None or img.isNull():
                self.signals.full_resolution_failed.emit(path, "Não foi possível ler a imagem.")
                return

            img = self._limit_image_memory(img, max_bytes)
            self.signals.full_resolution_loaded.emit(path, img)
        except Exception as e:
            print(f"Erro zoom {path}: {e}")
            self.signals.full_resolution_failed.emit(path, str(e))

    def _decode_raw_for_zoom(self, path, max_bytes):
        if rawpy is None:
            return None

        with rawpy.imread(path) as raw:
            estimated_bytes = raw.sizes.width * raw.sizes.height * 3
            use_half_size = estimated_bytes > max_bytes
            rgb = raw.postprocess(
                use_camera_wb=True,
                output_color=rawpy.ColorSpace.sRGB,
                output_bps=8,
                half_size=use_half_size,
            )

        height, width = rgb.shape[:2]
        image = QImage(
            rgb.data,
            width,
            height,
            int(rgb.strides[0]),
            QImage.Format_RGB888,
        )
        return image.copy()

    @staticmethod
    def _limit_image_memory(image, max_bytes):
        current_bytes = image.sizeInBytes()
        if current_bytes <= max_bytes:
            return image

        scale = math.sqrt(max_bytes / float(current_bytes))
        target = QSize(
            max(1, int(image.width() * scale)),
            max(1, int(image.height() * scale)),
        )
        return image.scaled(target, Qt.KeepAspectRatio, Qt.SmoothTransformation)
