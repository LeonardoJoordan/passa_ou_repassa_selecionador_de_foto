import os
import math

from PySide6.QtCore import QThread, Signal, QObject, QSize, QMutex, QWaitCondition, Qt
from PySide6.QtGui import QImageReader, QImage
from formats import RAW_EXTENSIONS

try:
    import rawpy
except ImportError:
    rawpy = None


class LoaderSignals(QObject):
    # Sinais para comunicar com a interface (Main Thread)
    thumbnail_loaded = Signal(str, QImage)
    preview_loaded = Signal(str, QImage)
    full_resolution_loaded = Signal(str, QImage)
    full_resolution_failed = Signal(str, str)
    
class ImageLoaderWorker(QThread):
    def __init__(self):
        super().__init__()
        self.signals = LoaderSignals()
        self._raw_warning_shown = False
        
        # --- CONFIGURAÇÕES DE PERFORMANCE (O SEGREDO) ---
        self.thumb_size = QSize(160, 120)  # Tamanho nativo EXIF comum
        self.preview_size = QSize(720, 720) # Limite definido por você
        
        # Buffer (Janela Deslizante)
        self.buffer_range = (50, 100) # (Atrás, Frente)
        self.loaded_thumbs = set()   # Rastrea o que já carregamos para não repetir
        
        # Estado
        self.all_paths = []
        self.current_index = 0
        self.running = True
        self.needs_update = False
        self.full_resolution_request = None
        self.full_resolution_max_bytes = 256 * 1024 * 1024
        
        # Sincronização
        self.mutex = QMutex()
        self.condition = QWaitCondition()

    def set_paths(self, paths):
        """Recebe a lista bruta de arquivos ao abrir a pasta."""
        self.mutex.lock()
        self.all_paths = list(paths)
        self.loaded_thumbs.clear()
        self.current_index = 0
        self.needs_update = True
        self.condition.wakeOne()
        self.mutex.unlock()

    def update_position(self, index):
        """O Main avisa: 'O usuário pulou para a foto X'."""
        self.mutex.lock()
        self.current_index = index
        self.needs_update = True
        self.condition.wakeOne()
        self.mutex.unlock()

    def set_max_preview_size(self, size: QSize):
        """Define o novo limite máximo de tamanho para o preview."""
        self.mutex.lock()
        # Se o tamanho não mudou, não faz nada
        if self.preview_size == size:
            self.mutex.unlock()
            return

        self.preview_size = size
        # Dispara uma atualização para recarregar o preview atual, se necessário
        self.needs_update = True
        self.condition.wakeOne()
        self.mutex.unlock()

    def stop(self):
        self.mutex.lock()
        self.running = False
        self.condition.wakeAll()
        self.mutex.unlock()
        return self.wait(5000)

    def request_full_resolution(self, path, max_bytes=None):
        """Queue a full-resolution image without blocking the GUI thread."""
        self.mutex.lock()
        self.full_resolution_request = path
        if max_bytes is not None:
            self.full_resolution_max_bytes = max(16 * 1024 * 1024, int(max_bytes))
        self.needs_update = True
        self.condition.wakeOne()
        self.mutex.unlock()

    def run(self):
        """O Loop Infinito Inteligente."""
        while self.running:
            self.mutex.lock()
            
            # Se não tem nada novo para fazer, dorme para economizar CPU
            if not self.needs_update:
                self.condition.wait(self.mutex)
            
            if not self.running:
                self.mutex.unlock()
                break

            # Copia dados para trabalhar sem travar o mutex
            index = self.current_index
            paths = list(self.all_paths)
            preview_size = QSize(self.preview_size)
            full_request = self.full_resolution_request
            full_max_bytes = self.full_resolution_max_bytes
            self.full_resolution_request = None
            self.needs_update = False
            self.mutex.unlock()

            if full_request:
                self._load_full_resolution(full_request, full_max_bytes)

            if not paths:
                continue

            # --- ESTRATÉGIA DE PRIORIDADE (ALGORITMO) ---
            
            # 1. Prioridade Máxima: O Preview da Imagem Atual (Para o usuário ver agora)
            if 0 <= index < len(paths):
                self._load_preview(paths[index], preview_size)

            # 2. Prioridade Alta: O Preview da Próxima Imagem (Preload)
            if index + 1 < len(paths):
                self._load_preview(paths[index + 1], preview_size)

            # 3. Prioridade Média: Thumbnails da Janela Deslizante
            # Calcula a janela: [start ... index ... end]
            start = max(0, index - self.buffer_range[0])
            end = min(len(paths), index + self.buffer_range[1] + 1)

            # Carrega thumbnails que faltam nessa janela
            for i in range(start, end):
                if not self.running: break
                if self.needs_update: break # Usuário mudou rápido demais, aborta e recalcula!
                
                path = paths[i]
                if path not in self.loaded_thumbs:
                    self._load_thumbnail(path)
                    self.loaded_thumbs.add(path)

    def _extract_raw_preview(self, path):
        """Usa o rawpy para extrair o JPEG embutido sem processar o RAW."""
        if rawpy is None:
            if not self._raw_warning_shown:
                print("Aviso: rawpy não está instalado; arquivos RAW não terão preview dedicado.")
                self._raw_warning_shown = True
            return None

        try:
            with rawpy.imread(path) as raw:
                # Tenta extrair a thumbnail (geralmente é o preview Full HD embutido)
                thumb = raw.extract_thumb()
            
            # Converte os bytes extraídos direto para QImage
            if thumb.format == rawpy.ThumbFormat.JPEG:
                img = QImage.fromData(thumb.data)
                return img
            if thumb.format == rawpy.ThumbFormat.BITMAP:
                height, width = thumb.data.shape[:2]
                channels = 1 if len(thumb.data.shape) == 2 else thumb.data.shape[2]
                image_format = (
                    QImage.Format_Grayscale8 if channels == 1 else QImage.Format_RGB888
                )
                return QImage(
                    thumb.data.data,
                    width,
                    height,
                    int(thumb.data.strides[0]),
                    image_format,
                ).copy()
            return None
        except Exception as e:
            print(f"Erro ao ler RAW {path}: {e}")
            return None

    def _load_preview(self, path, preview_size):
        """Carrega a imagem 'grande' (Max 720px), suportando RAW e JPG."""
        try:
            img = None
            # SE FOR RAW: Usa a técnica do Photo Mechanic (rawpy)
            if path.lower().endswith(RAW_EXTENSIONS):
                img = self._extract_raw_preview(path)
                
                # Se conseguiu ler o RAW, redimensiona para o tamanho de preview
                if img and not img.isNull():
                    new_size = self._calculate_aspect_ratio(img.size(), preview_size)
                    img = img.scaled(new_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    self.signals.preview_loaded.emit(path, img)
                    return # Sai da função, trabalho feito

            # SE FOR JPG/PNG (ou se o RAW falhou): Usa o método padrão rápido do Qt
            reader = QImageReader(path)
            orig_size = reader.size()
            scaled_size = self._calculate_aspect_ratio(orig_size, preview_size)
            reader.setScaledSize(scaled_size)
            
            # Auto-rotação para JPGs
            reader.setAutoTransform(True)

            img_data = reader.read()
            if not img_data.isNull():
                self.signals.preview_loaded.emit(path, img_data)
                
        except Exception as e:
            print(f"Erro preview {path}: {e}")

    def _load_thumbnail(self, path):
        """Carrega a miniatura para a fita (Max 160px)."""
        try:
            img = None
            # SE FOR RAW
            if path.lower().endswith(RAW_EXTENSIONS):
                img = self._extract_raw_preview(path)
                
                if img and not img.isNull():
                    new_size = self._calculate_aspect_ratio(img.size(), self.thumb_size)
                    # Usa FastTransformation para thumbnails (ganha performance)
                    img = img.scaled(new_size, Qt.KeepAspectRatio, Qt.FastTransformation)
                    self.signals.thumbnail_loaded.emit(path, img)
                    return

            # SE FOR JPG/PNG
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            orig_size = reader.size()
            scaled_size = self._calculate_aspect_ratio(orig_size, self.thumb_size)
            reader.setScaledSize(scaled_size)
            
            img_data = reader.read()
            if not img_data.isNull():
                self.signals.thumbnail_loaded.emit(path, img_data)
        except Exception:
            pass

    def _calculate_aspect_ratio(self, current, maximum):
        if current.isEmpty(): return maximum
        w, h = current.width(), current.height()
        ratio = min(1.0, maximum.width() / w, maximum.height() / h)
        return QSize(int(w * ratio), int(h * ratio))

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
            return self._extract_raw_preview(path)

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
