import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

import export_service
from export_service import ExportJob, ExportOptions, export_job

XMP = "{http://ns.adobe.com/xap/1.0/}"
MICROSOFT = "{http://ns.microsoft.com/photo/1.0/}"
DC = "{http://purl.org/dc/elements/1.1/}"

PACKET = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:lr="http://ns.adobe.com/lightroom/1.0/" dc:format="image/jpeg" lr:note="ação"/>
<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" %s
</rdf:RDF></x:xmpmeta>
<?xpacket end="w"?>""" + " " * 200
AS_ATTRIBUTE = PACKET % 'xmp:Rating="4"/>'
AS_ELEMENT = PACKET % "><xmp:Rating>4</xmp:Rating></rdf:Description>"


class XmpRatingTests(unittest.TestCase):
    def export(self, rating, xmp=None, suffix=".jpg"):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / f"source{suffix}"
            destination = Path(temporary) / "out.jpeg"
            exif = Image.Exif()
            exif[18246] = 4
            options = {"xmp": xmp} if xmp else {}
            Image.new("RGB", (20, 10), "red").save(source, exif=exif, **options)
            with patch.object(export_service, "find_exiftool", return_value=None):
                result = export_job(
                    ExportJob(str(source), str(destination), rating), ExportOptions()
                )
            self.assertTrue(result.success, result.error)
            with Image.open(destination) as image:
                return image.getexif().get(18246), image.info.get("xmp"), result.warnings

    @staticmethod
    def values(xmp, name):
        root = ET.fromstring(xmp)
        return [
            element.attrib[name] for element in root.iter() if name in element.attrib
        ] + [element.text for element in root.iter(name)]

    def test_new_rating_replaces_the_old_one_everywhere(self):
        for label, packet in (("attribute", AS_ATTRIBUTE), ("element", AS_ELEMENT)):
            with self.subTest(label):
                exif, xmp, warnings = self.export(1, packet.encode())
                self.assertEqual(exif, 1)
                self.assertEqual(self.values(xmp, f"{XMP}Rating"), ["1"])
                self.assertEqual(self.values(xmp, f"{MICROSOFT}Rating"), ["1"])
                self.assertEqual(self.values(xmp, f"{DC}format"), ["image/jpeg"])
                self.assertIn('lr:note="ação"', xmp.decode())
                self.assertEqual(warnings, [])

    def test_rating_written_by_exiftool_is_replaced(self):
        packet = PACKET % (
            "xmlns:MicrosoftPhoto='http://ns.microsoft.com/photo/1.0'"
            ' MicrosoftPhoto:LensModel="50mm" MicrosoftPhoto:Rating="75"/>'
        )
        _, xmp, _ = self.export(1, packet.encode())
        exiftool_ns = "{http://ns.microsoft.com/photo/1.0}"
        self.assertEqual(self.values(xmp, f"{exiftool_ns}Rating"), ["1"])
        self.assertEqual(self.values(xmp, f"{MICROSOFT}Rating"), [])
        self.assertEqual(self.values(xmp, f"{exiftool_ns}LensModel"), ["50mm"])

    def test_photo_without_xmp_receives_the_rating(self):
        exif, xmp, _ = self.export(5)
        self.assertEqual(exif, 5)
        self.assertEqual(self.values(xmp, f"{XMP}Rating"), ["5"])
        self.assertEqual(self.values(xmp, f"{MICROSOFT}Rating"), ["99"])

    def test_unrated_export_keeps_the_original_xmp(self):
        exif, xmp, _ = self.export(0, AS_ATTRIBUTE.encode())
        self.assertEqual((exif, xmp), (4, AS_ATTRIBUTE.encode()))

    def test_unreadable_xmp_is_replaced_with_a_warning(self):
        exif, xmp, warnings = self.export(2, b"<broken")
        self.assertEqual(exif, 2)
        self.assertEqual(self.values(xmp, f"{XMP}Rating"), ["2"])
        self.assertEqual(len(warnings), 1)

    def test_xmp_larger_than_a_jpeg_segment_does_not_fail(self):
        big = (AS_ATTRIBUTE.replace("ação", "x" * 70000)).encode()
        for rating, expected in ((3, ["3"]), (0, None)):
            xmp, warning = export_service._xmp_for_jpeg(big, rating)
            self.assertTrue(warning)
            self.assertEqual(xmp and self.values(xmp, f"{XMP}Rating"), expected)


if __name__ == "__main__":
    unittest.main()
