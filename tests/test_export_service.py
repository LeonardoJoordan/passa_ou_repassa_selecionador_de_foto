import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image, ImageCms

import export_service


class ExportServiceTests(unittest.TestCase):
    def test_exports_jpeg_and_preserves_exif_icc_and_sidecar(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "photo.png"
            destination_folder = root / "output"
            destination_folder.mkdir()

            exif = Image.Exif()
            exif[271] = "CameraTest"
            exif[274] = 6
            profile = ImageCms.ImageCmsProfile(
                ImageCms.createProfile("sRGB")
            ).tobytes()
            Image.new("RGB", (400, 200), "red").save(
                source,
                exif=exif,
                icc_profile=profile,
            )
            source.with_suffix(".xmp").write_text(
                '<?xml version="1.0"?>'
                '<x:xmpmeta xmlns:x="adobe:ns:meta/" '
                'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                '<rdf:RDF><rdf:Description rdf:about="" custom="kept"/>'
                "</rdf:RDF></x:xmpmeta>",
                encoding="utf-8",
            )

            destination = Path(
                export_service.jpeg_destination(source, destination_folder)
            )
            job = export_service.ExportJob(str(source), str(destination), 4)
            options = export_service.ExportOptions(
                use_resize=True,
                resize_value=100,
            )

            with patch("export_service.find_exiftool", return_value=None):
                result = export_service.export_job(job, options)

            self.assertTrue(result.success, result.error)
            self.assertEqual(destination.suffix, ".jpeg")
            with Image.open(destination) as exported:
                self.assertEqual(exported.format, "JPEG")
                self.assertEqual(max(exported.size), 100)
                self.assertEqual(exported.getexif().get(271), "CameraTest")
                self.assertEqual(exported.getexif().get(274), 1)
                self.assertEqual(exported.getexif().get(18246), 4)
                self.assertTrue(exported.info.get("icc_profile"))

            sidecar = destination.with_suffix(".xmp")
            self.assertTrue(sidecar.exists())
            self.assertIn('custom="kept"', sidecar.read_text(encoding="utf-8"))

    def test_transparent_image_is_flattened_to_white_jpeg(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "transparent.webp"
            destination = root / "transparent.jpeg"
            Image.new("RGBA", (10, 10), (255, 0, 0, 0)).save(source)

            with patch("export_service.find_exiftool", return_value=None):
                result = export_service.export_job(
                    export_service.ExportJob(str(source), str(destination), 3),
                    export_service.ExportOptions(),
                )

            self.assertTrue(result.success, result.error)
            with Image.open(destination) as exported:
                red, green, blue = exported.convert("RGB").getpixel((5, 5))
                self.assertGreater(red, 240)
                self.assertGreater(green, 240)
                self.assertGreater(blue, 240)

    def test_failed_conversion_does_not_replace_existing_destination(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "broken.jpg"
            destination = root / "photo.jpeg"
            source.write_bytes(b"not an image")
            destination.write_bytes(b"existing destination")

            result = export_service.export_job(
                export_service.ExportJob(str(source), str(destination), 5),
                export_service.ExportOptions(),
            )

            self.assertFalse(result.success)
            self.assertEqual(destination.read_bytes(), b"existing destination")

    def test_unique_destination_considers_reserved_names_case_insensitively(self):
        with TemporaryDirectory() as temporary:
            preferred = Path(temporary) / "Photo.jpeg"
            unique = export_service.unique_destination(
                preferred,
                [Path(temporary) / "photo.jpeg"],
            )
            self.assertEqual(Path(unique).name, "Photo_2.jpeg")

    def test_source_sidecar_discovery_accepts_raw_sidecar_names(self):
        with TemporaryDirectory() as temporary:
            raw = Path(temporary) / "capture.NEF"
            raw.write_bytes(b"raw placeholder")
            sidecar = Path(temporary) / "capture.XMP"
            sidecar.write_text("<xmp/>", encoding="utf-8")
            self.assertEqual(
                export_service.source_sidecar_path(raw),
                str(sidecar),
            )

    def test_unrated_export_preserves_existing_rating_metadata(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "rated-source.jpg"
            destination = root / "exported.jpeg"

            exif = Image.Exif()
            exif[18246] = 5
            exif[18249] = 99
            Image.new("RGB", (20, 20), "green").save(source, exif=exif)
            source.with_suffix(".xmp").write_text(
                '<?xml version="1.0"?>'
                '<x:xmpmeta xmlns:x="adobe:ns:meta/" '
                'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
                'xmlns:xmp="http://ns.adobe.com/xap/1.0/">'
                '<rdf:RDF><rdf:Description rdf:about="" xmp:Rating="5"/>'
                "</rdf:RDF></x:xmpmeta>",
                encoding="utf-8",
            )

            with patch("export_service.find_exiftool", return_value=None):
                result = export_service.export_job(
                    export_service.ExportJob(
                        str(source),
                        str(destination),
                        0,
                    ),
                    export_service.ExportOptions(),
                )

            self.assertTrue(result.success, result.error)
            with Image.open(destination) as exported:
                self.assertEqual(exported.getexif().get(18246), 5)
                self.assertEqual(exported.getexif().get(18249), 99)
            self.assertIn(
                'xmp:Rating="5"',
                destination.with_suffix(".xmp").read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
