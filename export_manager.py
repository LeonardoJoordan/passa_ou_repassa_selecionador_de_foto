import os
import shutil
import subprocess
import xml.etree.ElementTree as ET

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None
    ImageOps = None


QUALITY_EXTENSIONS = {".jpg", ".jpeg", ".webp"}
EMBEDDED_RATING_EXTENSIONS = {".jpg", ".jpeg", ".tif", ".tiff"}
RAW_EXTENSIONS = {
    ".arw", ".cr2", ".cr3", ".nef", ".dng", ".orf",
    ".rw2", ".raf", ".srw", ".pef", ".x3f",
}
RATING_PERCENT = {
    1: 1,
    2: 25,
    3: 50,
    4: 75,
    5: 99,
}

XMP_META_NS = "adobe:ns:meta/"
RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XMP_NS = "http://ns.adobe.com/xap/1.0/"
MICROSOFT_PHOTO_NS = "http://ns.microsoft.com/photo/1.0/"

ET.register_namespace("x", XMP_META_NS)
ET.register_namespace("rdf", RDF_NS)
ET.register_namespace("xmp", XMP_NS)
ET.register_namespace("MicrosoftPhoto", MICROSOFT_PHOTO_NS)


def can_optimize_images():
    """Return True when Pillow is available for resize/quality exports."""
    return Image is not None and ImageOps is not None

def can_embed_ratings():
    """Return True when ExifTool is available for embedded metadata writes."""
    return _find_exiftool() is not None

def get_export_destination(source_path, dest_folder):
    return os.path.join(dest_folder, os.path.basename(source_path))

def export_file(source_path, dest_folder, settings):
    """
    Exporta um arquivo para a pasta de destino.
    Se resize/qualidade estiverem ativos e o formato for suportado,
    processa com Pillow. Caso contrario, copia o original.
    """
    filename = os.path.basename(source_path)
    final_dest_path = get_export_destination(source_path, dest_folder)

    try:
        use_resize = settings.get("use_resize", False)
        use_quality = settings.get("use_quality", False)

        if (use_resize or use_quality) and can_optimize_images():
            return _process_with_pillow(source_path, final_dest_path, settings)

        return _copy_simple(source_path, final_dest_path)

    except Exception as e:
        print(f"❌ Erro crítico ao exportar {filename}: {e}")
        return False

def _copy_simple(src, dst):
    """Cópia burra: apenas duplica o arquivo."""
    try:
        shutil.copy2(src, dst)
        return True
    except Exception as e:
        print(f"Erro na cópia simples: {e}")
        return False

def _is_transformable_format(src):
    transformable_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
    ext = os.path.splitext(src)[1].lower()
    return ext in transformable_exts

def _quality_supported(src):
    ext = os.path.splitext(src)[1].lower()
    return ext in QUALITY_EXTENSIONS

def _should_process_with_pillow(src, settings):
    if not _is_transformable_format(src):
        return False

    if settings.get("use_resize"):
        return True

    return bool(settings.get("use_quality") and _quality_supported(src))

def _process_with_pillow(src, dst, settings):
    """
    Processa a imagem com Pillow aplicando orientacao EXIF,
    redimensionamento proporcional e qualidade quando suportado.
    """
    try:
        if not _should_process_with_pillow(src, settings):
            return _copy_simple(src, dst)

        with Image.open(src) as img:
            img = ImageOps.exif_transpose(img)
            ext = os.path.splitext(dst)[1].lower()

            if settings.get("use_resize") and settings.get("resize_value"):
                max_side = int(settings["resize_value"])
                w, h = img.size
                current_max = max(w, h)

                if current_max > max_side:
                    scale = max_side / float(current_max)
                    new_size = (max(1, int(w * scale)), max(1, int(h * scale)))
                    img = img.resize(new_size, Image.Resampling.LANCZOS)

            save_kwargs = {}
            if settings.get("use_quality") and _quality_supported(dst):
                quality = int(settings.get("quality_value", 75))
                save_kwargs["quality"] = quality

            if ext in {".jpg", ".jpeg"} and img.mode not in {"RGB", "L"}:
                img = img.convert("RGB")

            img.save(dst, **save_kwargs)

        return True
    except Exception as e:
        print(f"Erro no processamento com Pillow: {e}")
        return False

def apply_rating_metadata(output_path, rating, source_path=None):
    """
    Grava a classificacao em metadados compativeis com Lightroom/Windows/Linux.
    Retorna (sucesso, mensagem). A copia/exportacao nao deve falhar por isso.
    """
    rating = _normalize_rating(rating)
    if rating == 0:
        return True, ""

    source = source_path or output_path
    if _is_raw_file(source):
        return _write_rating_sidecar(output_path, rating)

    if _can_embed_rating(output_path):
        exiftool = _find_exiftool()
        if not exiftool:
            return (
                False,
                "⚠️ ExifTool não encontrado; estrelas embutidas não foram gravadas "
                f"em {os.path.basename(output_path)}."
            )

        return _write_embedded_rating(output_path, rating, exiftool)

    return _write_rating_sidecar(output_path, rating)

def _normalize_rating(rating):
    try:
        value = int(rating)
    except (TypeError, ValueError):
        return 0

    if value < 1 or value > 5:
        return 0

    return value

def _is_raw_file(path):
    ext = os.path.splitext(path)[1].lower()
    return ext in RAW_EXTENSIONS

def _can_embed_rating(path):
    ext = os.path.splitext(path)[1].lower()
    return ext in EMBEDDED_RATING_EXTENSIONS

def _find_exiftool():
    executable = shutil.which("exiftool") or shutil.which("exiftool.exe")
    if executable:
        return executable

    base_dirs = [os.path.dirname(__file__), os.getcwd()]
    names = ["exiftool.exe", "exiftool"]
    for base_dir in base_dirs:
        for name in names:
            candidate = os.path.join(base_dir, name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate

    return None

def _write_embedded_rating(path, rating, exiftool):
    percent = RATING_PERCENT[rating]
    cmd = [
        exiftool,
        "-overwrite_original",
        "-P",
        f"-XMP-xmp:Rating={rating}",
        f"-XMP-microsoft:RatingPercent={percent}",
        f"-EXIF:Rating={rating}",
        f"-EXIF:RatingPercent={percent}",
        path,
    ]

    run_kwargs = {
        "check": True,
        "capture_output": True,
        "text": True,
    }
    if os.name == "nt":
        run_kwargs["creationflags"] = 0x08000000

    try:
        subprocess.run(cmd, **run_kwargs)
        return True, f"⭐ {rating} estrela(s) gravada(s): {os.path.basename(path)}"
    except subprocess.CalledProcessError as e:
        error = (e.stderr or e.stdout or "").strip()
        if not error:
            error = "ExifTool retornou erro sem detalhes."
        return False, f"⚠️ Falha ao gravar estrelas em {os.path.basename(path)}: {error}"
    except OSError as e:
        return False, f"⚠️ Falha ao executar ExifTool: {e}"

def _write_rating_sidecar(path, rating):
    sidecar_path = _sidecar_path(path)

    try:
        if os.path.exists(sidecar_path):
            tree = ET.parse(sidecar_path)
            root = tree.getroot()
        else:
            root = _create_xmp_root()
            tree = ET.ElementTree(root)

        description = _find_or_create_rdf_description(root)
        description.set(f"{{{XMP_NS}}}Rating", str(rating))
        description.set(f"{{{MICROSOFT_PHOTO_NS}}}Rating", str(RATING_PERCENT[rating]))

        tree.write(sidecar_path, encoding="utf-8", xml_declaration=True)
        return True, f"⭐ {rating} estrela(s) gravada(s) no XMP: {os.path.basename(sidecar_path)}"
    except ET.ParseError as e:
        return False, f"⚠️ XMP inválido em {os.path.basename(sidecar_path)}: {e}"
    except OSError as e:
        return False, f"⚠️ Falha ao gravar XMP {os.path.basename(sidecar_path)}: {e}"

def _sidecar_path(path):
    root, ext = os.path.splitext(path)
    if ext.lower() in RAW_EXTENSIONS:
        return root + ".xmp"

    return path + ".xmp"

def _create_xmp_root():
    root = ET.Element(f"{{{XMP_META_NS}}}xmpmeta")
    rdf = ET.SubElement(root, f"{{{RDF_NS}}}RDF")
    ET.SubElement(rdf, f"{{{RDF_NS}}}Description", {f"{{{RDF_NS}}}about": ""})
    return root

def _find_or_create_rdf_description(root):
    if root.tag == f"{{{RDF_NS}}}RDF":
        rdf = root
    else:
        rdf = root.find(f".//{{{RDF_NS}}}RDF")
        if rdf is None:
            rdf = ET.SubElement(root, f"{{{RDF_NS}}}RDF")

    description = rdf.find(f"{{{RDF_NS}}}Description")
    if description is None:
        description = ET.SubElement(
            rdf,
            f"{{{RDF_NS}}}Description",
            {f"{{{RDF_NS}}}about": ""},
        )

    return description
