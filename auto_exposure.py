"""Correção automática de luz para a exportação.

Corrige, não edita: aplica o mesmo ganho aos três canais, portanto não muda
balanço de branco, matiz nem saturação, e mantém o branco no branco. A rede
neural só localiza rostos, para medir a luz neles; ela não altera pixels.

As constantes foram calibradas com avaliações de fotos jornalísticas reais.
Todas as medidas de luz estão em EV: log2 da luminância linear (branco = 0).
"""

import datetime
import math
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

try:
    import cv2
except ImportError:
    cv2 = None

FACE_MODEL = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"
ANALYSIS_SIZE = 1200
MAP_SIZE = 512
MIN_FACE_PIXELS = 22
# Perto do branco, escurecer mais que isso revela blocos e faixas do JPEG.
MAX_DARKENING = -1.0
STRENGTHS = {"light": 0.6, "normal": 1.0, "strong": 1.5}

SEQUENCE_WINDOW_SECONDS = 90
SEQUENCE_DECAY_SECONDS = 20

_LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
_thread_state = threading.local()


@dataclass(frozen=True)
class Face:
    size: float  # Largura relativa à da foto.
    light: float  # Parte iluminada do rosto, em EV.


@dataclass(frozen=True)
class LightMeasure:
    median: float
    p75: float
    p95: float
    deep_shadow: float  # Fração da foto em sombra pesada.
    black: float  # Fração praticamente preta.
    faces: tuple = ()
    iso: float = 100.0
    timestamp: float | None = None


@dataclass(frozen=True)
class Correction:
    exposure: float = 0.0
    shadows: float = 0.0
    highlights: float = 0.0

    def __bool__(self):
        return bool(self.exposure or self.shadows or self.highlights)

    def scaled(self, strength):
        return Correction(
            self.exposure * strength,
            self.shadows * strength,
            self.highlights * strength,
        )

    def describe(self):
        parts = []
        if self.exposure:
            parts.append(f"exposição {self.exposure:+.1f} EV".replace(".", ","))
        if self.shadows:
            parts.append(f"sombras +{self.shadows:.0%}")
        if self.highlights:
            parts.append(f"altas luzes -{self.highlights:.0%}")
        return ", ".join(parts) or "sem alteração"


def is_available():
    return cv2 is not None and FACE_MODEL.is_file()


# --- MEDIÇÃO ---


def measure(image):
    """Mede uma imagem Pillow já na orientação final."""
    exif = image.getexif()
    capture = exif.get_ifd(0x8769)
    small = image.convert("RGB")
    small.thumbnail((ANALYSIS_SIZE, ANALYSIS_SIZE))
    pixels = np.asarray(small)
    luminance = _to_linear(pixels) @ _LUMA
    light = np.log2(luminance + 1e-4)
    median, p75, p95 = (
        float(value) for value in np.percentile(light, (50, 75, 95))
    )
    return LightMeasure(
        median=median,
        p75=p75,
        p95=p95,
        deep_shadow=float(((luminance > 0.002) & (luminance < 0.02)).mean()),
        black=float((luminance < 0.002).mean()),
        faces=_measure_faces(pixels, luminance),
        iso=_iso(capture.get(34855)),
        timestamp=_timestamp(capture.get(36867)),
    )


def _measure_faces(pixels, luminance):
    height, width = pixels.shape[:2]
    detector = getattr(_thread_state, "detector", None)
    if detector is None:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        # O detector guarda estado; cada thread precisa do seu.
        detector = cv2.FaceDetectorYN.create(
            str(FACE_MODEL), "", (320, 320), 0.7, 0.3, 500
        )
        _thread_state.detector = detector
    detector.setInputSize((width, height))
    _, detections = detector.detect(cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR))

    faces = []
    for x, y, face_width, face_height in (
        detections[:, :4] if detections is not None else ()
    ):
        if face_width < MIN_FACE_PIXELS:
            continue
        # O miolo evita capacete, cabelo e fundo.
        area = luminance[
            max(0, int(y + 0.3 * face_height)) : int(y + 0.85 * face_height),
            max(0, int(x + 0.2 * face_width)) : int(x + 0.8 * face_width),
        ]
        if area.size:
            light = math.log2(float(np.percentile(area, 85)) + 1e-4)
            faces.append(Face(float(face_width / width), light))
    return tuple(faces)


def _iso(value):
    if isinstance(value, (tuple, list)):
        value = value[0] if value else None
    try:
        return max(1.0, float(value))
    except (TypeError, ValueError):
        return 100.0


def _timestamp(value):
    try:
        return datetime.datetime.strptime(
            str(value).strip("\x00 "), "%Y:%m:%d %H:%M:%S"
        ).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


# --- DECISÃO ---


def decide(measure):
    """Escolhe a menor correção que resolve; foto boa fica intacta."""
    largest = max((face.size for face in measure.faces), default=0)
    # Um rosto principal bem iluminado prova que a exposição está certa, mesmo
    # que fardas ou fundo escuros derrubem a média da foto.
    face_light = max(
        (face.light for face in measure.faces if face.size >= largest / 2),
        default=None,
    )
    if face_light is not None:
        missing = -1.0 - face_light
        well_lit = face_light > -0.9
    else:
        missing = -1.5 - measure.p95
        well_lit = measure.p95 > -1.1

    night = _clamp((measure.black - 0.1) / 0.2)
    noisy = _clamp((math.log2(measure.iso) - 12.6) / 2)
    caution = max(night, noisy)

    exposure = min(
        0.5 * max(0.0, missing - 0.4),
        max(0.0, -2.2 - measure.median),  # A cena já clara limita o ganho.
        1.5 - 0.5 * caution,
    )
    unresolved = max(0.0, missing - 0.4 - exposure)

    shadows = 0.75 * _clamp((measure.deep_shadow - 0.05) / 0.3)
    if well_lit:
        shadows *= 0.4
    elif face_light is not None:
        shadows = max(shadows, min(0.9, 0.45 * unresolved))
    shadows *= 1 - 0.4 * caution

    highlights = _clamp((measure.p75 + 1.4) / 0.8) * _clamp((measure.p95 + 0.5) / 0.4)
    highlights = _clamp((highlights - 0.2) / 0.6)
    if highlights:
        if face_light is not None:
            share = _clamp((face_light + 1.2) / 0.8, 0.4, 1.0)
        else:
            share = _clamp((measure.median + 2.4) / 0.6)
        exposure -= 0.8 * highlights * share

    return Correction(
        exposure if abs(exposure) >= 0.12 else 0.0,
        shadows if shadows >= 0.1 else 0.0,
        highlights if highlights >= 0.1 else 0.0,
    )


def decide_all(measures):
    """Decide para o lote; fotos seguidas e parecidas recebem ajuste parecido."""
    decisions = {key: decide(value) for key, value in measures.items()}
    timed = sorted(
        (value.timestamp, key)
        for key, value in measures.items()
        if value.timestamp is not None
    )
    smoothed = dict(decisions)
    start = 0
    for timestamp, key in timed:
        while timestamp - timed[start][0] >= SEQUENCE_WINDOW_SECONDS:
            start += 1
        total = 0.0
        sums = [0.0, 0.0, 0.0]
        for index in range(start, len(timed)):
            other_time, other = timed[index]
            if other_time - timestamp >= SEQUENCE_WINDOW_SECONDS:
                break
            weight = math.exp(
                -abs(other_time - timestamp) / SEQUENCE_DECAY_SECONDS
                - ((measures[key].median - measures[other].median) / 0.5) ** 2
                - ((measures[key].p95 - measures[other].p95) / 0.5) ** 2
            )
            decision = decisions[other]
            total += weight
            sums[0] += weight * decision.exposure
            sums[1] += weight * decision.shadows
            sums[2] += weight * decision.highlights
        smoothed[key] = Correction(
            *(value / total if abs(value / total) >= 0.08 else 0.0 for value in sums)
        )
    return smoothed


# --- APLICAÇÃO ---


def apply(pixels, correction):
    """Corrige um array RGB uint8 e devolve outro."""
    if not correction:
        return pixels
    height, width = pixels.shape[:2]
    # Interpolar o ganho já convertido evita uma potência por pixel.
    gain_map = np.exp2(_gain_map(pixels, correction))
    map_height, map_width = gain_map.shape
    result = np.empty_like(pixels)
    encode = _encode_table()
    rows_per_block = 64  # Cabe no cache e limita a memória por thread.
    columns = (np.arange(width, dtype=np.float32) + 0.5) * map_width / width - 0.5
    columns = np.tile(columns, (rows_per_block, 1))
    for top in range(0, height, rows_per_block):
        block = pixels[top : top + rows_per_block]
        count = len(block)
        rows = np.arange(top, top + count, dtype=np.float32)
        rows = (rows + 0.5) * map_height / height - 0.5
        gain = cv2.remap(
            gain_map,
            columns[:count],
            np.repeat(rows[:, None], width, axis=1),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        # Curva que leva 0 a 0 e 1 a 1: clareia ou escurece sem estourar.
        peak = _LINEAR_TABLE.take(block.max(axis=2))
        factor = gain / (1 + (gain - 1) * peak)
        linear = cv2.LUT(block, _LINEAR_TABLE)
        linear *= (factor * 65535)[..., None]
        linear += 0.5
        np.take(
            encode, linear.astype(np.uint16), out=result[top : top + count], mode="clip"
        )
    return result


def _gain_map(pixels, correction):
    height, width = pixels.shape[:2]
    scale = min(1.0, MAP_SIZE / max(height, width))
    small = cv2.resize(
        pixels,
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    light = np.log2(np.maximum(_to_linear(small) @ _LUMA, 2.0**-11))
    base = _smooth_keeping_edges(light, max(4, small.shape[1] // 32), 0.4)

    gain = np.full(base.shape, correction.exposure, np.float32)
    if correction.shadows:
        lifted = base + correction.exposure
        mask = _smoothstep((-3.2 - lifted) / 2.5)
        mask *= np.clip((lifted + 11) / 3, 0.25, 1)  # Preto profundo é só ruído.
        gain += 1.35 * correction.shadows * mask
    if correction.highlights:
        gain -= 1.5 * correction.highlights * _smoothstep((base + 2.2) / 1.7)
    return np.maximum(gain, MAX_DARKENING).astype(np.float32)


def _smooth_keeping_edges(values, radius, epsilon):
    """Filtro guiado: separa regiões de luz sem criar halos nos contornos."""
    size = (2 * radius + 1, 2 * radius + 1)

    def blur(array):
        return cv2.blur(array, size, borderType=cv2.BORDER_REPLICATE)

    mean = blur(values)
    variance = blur(values * values) - mean * mean
    slope = variance / (variance + epsilon)
    return blur(slope) * values + blur(mean * (1 - slope))


def _smoothstep(values):
    values = np.clip(values, 0, 1)
    return values * values * (3 - 2 * values)


def _clamp(value, low=0.0, high=1.0):
    return min(high, max(low, value))


def _srgb_to_linear(values):
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


_LINEAR_TABLE = _srgb_to_linear(np.arange(256) / 255).astype(np.float32)
_ENCODE_TABLE = None


def _to_linear(pixels):
    return _LINEAR_TABLE[pixels]


def _encode_table():
    global _ENCODE_TABLE
    if _ENCODE_TABLE is None:
        linear = np.arange(65536) / 65535
        encoded = np.where(
            linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055
        )
        _ENCODE_TABLE = (encoded * 255 + 0.5).astype(np.uint8)
    return _ENCODE_TABLE
