import functools
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.dom import XMLNS_NAMESPACE, minidom
from xml.parsers.expat import ExpatError

import numpy

import auto_exposure

try:
    from PIL import Image, ImageCms, ImageOps
except ImportError:
    Image = None
    ImageCms = None
    ImageOps = None

try:
    import rawpy
except ImportError:
    rawpy = None

from formats import RAW_EXTENSIONS

RATING_PERCENT = {1: 1, 2: 25, 3: 50, 4: 75, 5: 99}
XMP_META_NS = "adobe:ns:meta/"
RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XMP_NS = "http://ns.adobe.com/xap/1.0/"
MICROSOFT_PHOTO_NS = "http://ns.microsoft.com/photo/1.0/"

# O ExifTool grava este namespace sem a barra final; o Windows, com ela.
MICROSOFT_PHOTO_EXIFTOOL_NS = MICROSOFT_PHOTO_NS.rstrip("/")
EMPTY_XMP = (
    f'<x:xmpmeta xmlns:x="{XMP_META_NS}"><rdf:RDF xmlns:rdf="{RDF_NS}"/></x:xmpmeta>'
).encode()
JPEG_XMP_MAX_BYTES = 65504  # Limite de um segmento APP1.


@dataclass(frozen=True)
class ExportOptions:
    use_resize: bool = False
    resize_value: int = 1920
    use_quality: bool = False
    quality_value: int = 95
    auto_exposure: bool = False
    exposure_strength: str = "normal"

    @property
    def jpeg_quality(self):
        return max(10, min(100, self.quality_value if self.use_quality else 95))


@dataclass(frozen=True)
class ExportJob:
    source_path: str
    destination_path: str
    rating: int


@dataclass
class ExportResult:
    job: ExportJob
    success: bool
    warnings: list[str] = field(default_factory=list)
    error: str = ""


@dataclass
class ExportBatchSummary:
    results: list[ExportResult] = field(default_factory=list)
    cancelled: bool = False

    @property
    def succeeded(self):
        return sum(result.success for result in self.results)

    @property
    def failed(self):
        return sum(not result.success for result in self.results)

    @property
    def warning_count(self):
        return sum(len(result.warnings) for result in self.results)


def can_convert_images():
    return Image is not None and ImageOps is not None


def can_convert_raw():
    return can_convert_images() and rawpy is not None


def find_exiftool():
    executable = shutil.which("exiftool") or shutil.which("exiftool.exe")
    if executable:
        return executable

    base_dirs = (Path(__file__).resolve().parent, Path.cwd())
    for base_dir in base_dirs:
        for name in ("exiftool.exe", "exiftool"):
            candidate = base_dir / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def jpeg_destination(source_path, destination_folder):
    stem = Path(source_path).stem
    return str(Path(destination_folder) / f"{stem}.jpeg")


def unique_destination(
    preferred_path, reserved_paths=(), source_path=None, reserved_keys=None
):
    """reserved_keys aceita um conjunto pronto de collision_key()."""
    preferred = Path(preferred_path)
    reserved = (
        reserved_keys
        if reserved_keys is not None
        else {_collision_key(path) for path in reserved_paths}
    )
    candidate = preferred
    suffix = 2
    while (
        candidate.exists()
        or _collision_key(candidate) in reserved
        or (
            source_path is not None
            and source_sidecar_path(source_path) is not None
            and destination_sidecar_exists(candidate)
        )
    ):
        candidate = preferred.with_name(f"{preferred.stem}_{suffix}{preferred.suffix}")
        suffix += 1
    return str(candidate)


def paths_collide(path, reserved_paths=()):
    normalized = _collision_key(path)
    return os.path.exists(path) or normalized in {
        _collision_key(item) for item in reserved_paths
    }


def collision_key(path):
    return _collision_key(path)


def source_sidecar_path(source_path):
    sidecar = _source_sidecar(Path(source_path))
    return str(sidecar) if sidecar is not None else None


def destination_sidecar_exists(destination_path):
    destination = Path(destination_path)
    return (
        destination.with_suffix(".xmp").exists()
        or destination.with_suffix(".XMP").exists()
    )


def _collision_key(path):
    return os.path.abspath(os.fspath(path)).casefold()


def measure_light(source_path):
    """Mede a luz de uma foto; RAW não participa da correção automática."""
    if source_path.lower().endswith(RAW_EXTENSIONS):
        return None
    with Image.open(source_path) as opened:
        # O JPEG já pode ser lido reduzido, muito mais rápido.
        size = auto_exposure.ANALYSIS_SIZE
        opened.draft("RGB", (size, size))
        return auto_exposure.measure(
            _flatten_to_rgb(ImageOps.exif_transpose(opened))
        )


def export_job(job, options, correction=None):
    source = Path(job.source_path)
    destination = Path(job.destination_path)
    warnings = []

    if not source.is_file():
        return ExportResult(job, False, error="Arquivo de origem não encontrado.")
    if not can_convert_images():
        return ExportResult(job, False, error="Pillow não está disponível para converter em JPEG.")
    if source.suffix.lower() in RAW_EXTENSIONS and rawpy is None:
        return ExportResult(job, False, error="rawpy não está disponível para converter o arquivo RAW.")

    temp_path = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        file_handle, temp_path = tempfile.mkstemp(
            prefix=f".{destination.stem}.",
            suffix=".tmp.jpeg",
            dir=destination.parent,
        )
        os.close(file_handle)

        fallback_metadata = _convert_source_to_jpeg(
            source, Path(temp_path), options, job.rating, correction
        )
        metadata_warning = _copy_embedded_metadata(
            source, Path(temp_path), job.rating, fallback_metadata
        )
        if metadata_warning:
            warnings.append(metadata_warning)

        os.replace(temp_path, destination)
        temp_path = None
        try:
            shutil.copystat(source, destination)
        except OSError as exc:
            warnings.append(f"Não foi possível preservar as datas do arquivo: {exc}")

        sidecar_warning = _copy_source_sidecar(source, destination, job.rating)
        if sidecar_warning:
            warnings.append(sidecar_warning)

        return ExportResult(job, True, warnings=warnings)
    except Exception as exc:
        return ExportResult(job, False, warnings=warnings, error=str(exc))
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def _convert_source_to_jpeg(source, destination, options, rating, correction=None):
    if source.suffix.lower() in RAW_EXTENSIONS:
        image = _open_raw(source)
        original_info = {}
    else:
        with Image.open(source) as opened:
            original_info = dict(opened.info)
            image = ImageOps.exif_transpose(opened)
            image.load()

    image = _flatten_to_rgb(image)
    if options.use_resize and options.resize_value:
        image.thumbnail(
            (int(options.resize_value), int(options.resize_value)),
            Image.Resampling.LANCZOS,
        )

    exif = image.getexif()
    rating_value = _normalize_rating(rating)
    if rating_value:
        exif[18246] = rating_value
        exif[18249] = RATING_PERCENT[rating_value]
    exif[274] = 1
    if correction:
        image = _correct_light(image, correction)

    save_options = {
        "format": "JPEG",
        "quality": options.jpeg_quality,
        "optimize": True,
        "exif": exif.tobytes(),
    }
    icc_profile = original_info.get("icc_profile") or _srgb_profile_bytes()
    if icc_profile:
        save_options["icc_profile"] = icc_profile

    xmp, xmp_warning = _xmp_for_jpeg(original_info.get("xmp"), rating_value)
    if xmp:
        save_options["xmp"] = xmp

    image.save(destination, **save_options)
    return {
        "had_exif": bool(exif),
        "had_icc": bool(icc_profile),
        "had_xmp": bool(xmp),
        "xmp_warning": xmp_warning,
    }


def _correct_light(image, correction):
    pixels = numpy.asarray(image.convert("RGB"))
    corrected = Image.fromarray(auto_exposure.apply(pixels, correction))
    return corrected if image.mode == "RGB" else corrected.convert(image.mode)


def _open_raw(path):
    with rawpy.imread(str(path)) as raw:
        rgb = raw.postprocess(
            use_camera_wb=True,
            output_color=rawpy.ColorSpace.sRGB,
            output_bps=8,
        )
    return Image.fromarray(rgb, "RGB")


def _flatten_to_rgb(image):
    if image.mode in {"RGBA", "LA"} or (
        image.mode == "P" and "transparency" in image.info
    ):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode not in {"RGB", "L"}:
        return image.convert("RGB")
    return image


@functools.lru_cache(maxsize=1)
def _srgb_profile_bytes():
    if ImageCms is None:
        return None
    try:
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        return profile.tobytes()
    except Exception:
        return None


def _copy_embedded_metadata(source, destination, rating, fallback_metadata):
    exiftool = find_exiftool()
    if not exiftool:
        if source.suffix.lower() in RAW_EXTENSIONS:
            return "ExifTool não encontrado; metadados completos do RAW não puderam ser incorporados."
        if not fallback_metadata["had_exif"]:
            return "A origem não forneceu metadados EXIF legíveis."
        return fallback_metadata["xmp_warning"]

    value = _normalize_rating(rating)
    command = [
        exiftool,
        "-overwrite_original",
        "-P",
        "-TagsFromFile",
        str(source),
        "-all:all",
        "-icc_profile",
        "-Orientation#=1",
    ]
    if value:
        command.extend(
            (
                f"-XMP-xmp:Rating={value}",
                f"-XMP-microsoft:RatingPercent={RATING_PERCENT[value]}",
                f"-EXIF:Rating={value}",
                f"-EXIF:RatingPercent={RATING_PERCENT[value]}",
            )
        )
    command.append(str(destination))
    try:
        subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        return ""
    except subprocess.CalledProcessError as exc:
        details = (exc.stderr or exc.stdout or "").strip()
        return f"ExifTool não conseguiu copiar todos os metadados: {details or exc}"
    except OSError as exc:
        return f"Não foi possível executar o ExifTool: {exc}"


def _source_sidecar(source):
    candidates = (
        source.with_suffix(".xmp"),
        source.with_suffix(".XMP"),
        Path(f"{source}.xmp"),
        Path(f"{source}.XMP"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _copy_source_sidecar(source, destination, rating):
    source_sidecar = _source_sidecar(source)
    if source_sidecar is None:
        return ""

    destination_sidecar = destination.with_suffix(".xmp")
    uppercase_sidecar = destination.with_suffix(".XMP")
    if uppercase_sidecar.exists() and not destination_sidecar.exists():
        destination_sidecar = uppercase_sidecar
    temporary = destination_sidecar.with_name(f".{destination_sidecar.name}.tmp")
    try:
        shutil.copy2(source_sidecar, temporary)
        warning = (
            _write_sidecar_rating(temporary, rating)
            if _normalize_rating(rating)
            else ""
        )
        os.replace(temporary, destination_sidecar)
        return warning
    except OSError as exc:
        return f"Não foi possível copiar o sidecar {source_sidecar.name}: {exc}"
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass


def _write_sidecar_rating(path, rating):
    value = _normalize_rating(rating)
    if not value:
        return ""
    exiftool = find_exiftool()
    if exiftool:
        command = [
            exiftool,
            "-overwrite_original",
            "-P",
            f"-XMP-xmp:Rating={value}",
            f"-XMP-microsoft:RatingPercent={RATING_PERCENT.get(value, 0)}",
            str(path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True)
            return ""
        except (OSError, subprocess.CalledProcessError) as exc:
            return f"O sidecar foi copiado, mas sua classificação não pôde ser atualizada: {exc}"

    try:
        path.write_bytes(_set_xmp_rating(path.read_bytes(), value))
        return ""
    except (ExpatError, OSError, ValueError) as exc:
        return f"O sidecar foi copiado, mas sua classificação não pôde ser atualizada: {exc}"


def _xmp_for_jpeg(xmp, value):
    """Retorna o XMP com a mesma nota gravada no EXIF e um eventual aviso."""
    if isinstance(xmp, str):
        xmp = xmp.encode("utf-8")
    warning = ""
    if value:
        try:
            xmp = _set_xmp_rating(xmp or EMPTY_XMP, value)
        except (ExpatError, ValueError):
            # Manter o XMP ilegível poderia contradizer a nota escolhida.
            xmp = _set_xmp_rating(EMPTY_XMP, value)
            warning = "O XMP da origem estava ilegível e foi substituído pela classificação."
    if xmp and len(xmp) > JPEG_XMP_MAX_BYTES:
        xmp = _set_xmp_rating(EMPTY_XMP, value) if value else None
        warning = "O XMP da origem é grande demais para um JPEG e não foi copiado."
    return xmp, warning


def _set_xmp_rating(data, value):
    """Troca a classificação de um XMP, preservando os demais campos."""
    document = minidom.parseString(data.strip(b"\x00 \t\r\n"))
    root = document.documentElement
    for namespace in (XMP_NS, MICROSOFT_PHOTO_NS, MICROSOFT_PHOTO_EXIFTOOL_NS):
        # A nota pode ser atributo ou elemento, em qualquer rdf:Description.
        for element in root.getElementsByTagNameNS(namespace, "Rating"):
            element.parentNode.removeChild(element)
        for element in root.getElementsByTagNameNS(RDF_NS, "Description"):
            if element.hasAttributeNS(namespace, "Rating"):
                element.removeAttributeNS(namespace, "Rating")

    description = _find_or_create_rdf_description(document)
    # Mantém a variante já usada, para não invalidar outros campos dela.
    declared = MICROSOFT_PHOTO_EXIFTOOL_NS.encode()
    uses_exiftool_variant = any(
        quote + declared + quote in data for quote in (b"'", b'"')
    )
    microsoft_ns = (
        MICROSOFT_PHOTO_EXIFTOOL_NS if uses_exiftool_variant else MICROSOFT_PHOTO_NS
    )
    fields = (
        ("xmp", XMP_NS, value),
        ("MicrosoftPhoto", microsoft_ns, RATING_PERCENT[value]),
    )
    for prefix, namespace, rating in fields:
        description.setAttributeNS(XMLNS_NAMESPACE, f"xmlns:{prefix}", namespace)
        description.setAttributeNS(namespace, f"{prefix}:Rating", str(rating))
    return "".join(node.toxml() for node in document.childNodes).encode("utf-8")


def _find_or_create_rdf_description(document):
    root = document.documentElement
    if root.namespaceURI == RDF_NS and root.localName == "RDF":
        rdf = root
    else:
        rdf = next(iter(root.getElementsByTagNameNS(RDF_NS, "RDF")), None)
        if rdf is None:
            rdf = document.createElementNS(RDF_NS, "rdf:RDF")
            rdf.setAttributeNS(XMLNS_NAMESPACE, "xmlns:rdf", RDF_NS)
            root.appendChild(rdf)

    for child in rdf.childNodes:
        if child.namespaceURI == RDF_NS and child.localName == "Description":
            return child

    description = document.createElementNS(RDF_NS, "rdf:Description")
    description.setAttributeNS(XMLNS_NAMESPACE, "xmlns:rdf", RDF_NS)
    description.setAttributeNS(RDF_NS, "rdf:about", "")
    rdf.appendChild(description)
    return description


def _normalize_rating(rating):
    try:
        value = int(rating)
    except (TypeError, ValueError):
        return 0
    return value if 1 <= value <= 5 else 0
