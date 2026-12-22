import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image

import auto_exposure
from auto_exposure import Correction, Face, LightMeasure, apply, decide, decide_all
from export_service import ExportJob, ExportOptions, export_job
from workers import ExportWorker


def light(**changes):
    values = dict(median=-3.0, p75=-2.0, p95=-0.9, deep_shadow=0.02, black=0.0)
    values.update(changes)
    return LightMeasure(**values)


class DecisionTests(unittest.TestCase):
    def test_good_photo_is_left_alone(self):
        self.assertFalse(decide(light()))

    def test_lit_face_blocks_exposure_even_with_dark_uniforms(self):
        dark = dict(median=-5.0, p75=-3.4, p95=-1.2, deep_shadow=0.38)
        with_face = decide(light(faces=(Face(0.1, -0.7),), **dark))
        self.assertEqual(with_face.exposure, 0)
        self.assertLess(with_face.shadows, 0.35)
        dark_face = decide(light(faces=(Face(0.1, -3.2),), **dark))
        self.assertGreater(dark_face.exposure, 0.5)

    def test_overexposed_photo_is_darkened(self):
        result = decide(
            light(median=-1.9, p75=-0.6, p95=-0.1, faces=(Face(0.07, -0.05),))
        )
        self.assertLess(result.exposure, -0.5)
        self.assertGreater(result.highlights, 0.9)

    def test_exposure_is_limited_and_softer_at_night(self):
        day = decide(light(median=-8, p75=-7, p95=-6))
        night = decide(light(median=-8, p75=-7, p95=-6, black=0.4, iso=25600))
        self.assertAlmostEqual(day.exposure, 1.5)
        self.assertAlmostEqual(night.exposure, 1.0)

    def test_similar_photos_in_a_sequence_get_similar_corrections(self):
        measures = {
            "a": light(median=-4, p95=-2.5, timestamp=100.0),
            "b": light(median=-4, p95=-2.9, timestamp=102.0),
            "later": light(median=-4, p95=-2.9, timestamp=5000.0),
            "undated": light(median=-4, p95=-2.9),
        }
        alone = {key: decide(value).exposure for key, value in measures.items()}
        result = {key: value.exposure for key, value in decide_all(measures).items()}
        self.assertLess(result["b"] - result["a"], alone["b"] - alone["a"])
        self.assertAlmostEqual(result["later"], alone["later"])
        self.assertAlmostEqual(result["undated"], alone["undated"])


class ApplyTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(3)
        small = rng.integers(20, 235, (12, 18, 3), dtype=np.uint8)
        self.pixels = np.asarray(Image.fromarray(small).resize((540, 360)))

    def test_color_balance_is_preserved(self):
        for correction in (Correction(0.8, 0.5, 0), Correction(-0.6, 0, 1)):
            result = apply(self.pixels, correction)
            before = auto_exposure._to_linear(self.pixels)
            after = auto_exposure._to_linear(result)
            before = before / before.sum(axis=2, keepdims=True)
            after = after / after.sum(axis=2, keepdims=True)
            # Em pixels escuros o arredondamento de 8 bits domina a proporção.
            visible = np.minimum(self.pixels, result).min(axis=2) > 60
            self.assertGreater(visible.mean(), 0.2)
            self.assertLess(np.abs(before - after)[visible].max(), 0.01)

    def test_black_and_white_stay_fixed(self):
        pixels = np.zeros((64, 64, 3), np.uint8)
        pixels[:, 32:] = 255
        for exposure in (-1, 1.5):
            np.testing.assert_array_equal(apply(pixels, Correction(exposure)), pixels)

    def test_direction_of_each_adjustment(self):
        mean = self.pixels.mean()
        self.assertGreater(apply(self.pixels, Correction(0.7)).mean(), mean)
        self.assertLess(apply(self.pixels, Correction(-0.7)).mean(), mean)
        self.assertLess(apply(self.pixels, Correction(highlights=1)).mean(), mean)


class ExportTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def run_worker(self, jobs, **options):
        worker = ExportWorker(jobs, ExportOptions(**options))
        summaries, messages = [], []
        worker.completed.connect(summaries.append)
        worker.progress.connect(lambda done, total, text: messages.append(text))
        worker.run()
        return summaries[0], messages

    def make(self, name, mode="RGB", value=18):
        path = self.root / name
        exif = Image.Exif()
        exif[272] = "CamX"
        exif[274] = 6
        color = (value, value, value) if mode == "RGB" else value
        Image.new(mode, (90, 60), color).save(path, exif=exif)
        return ExportJob(str(path), str(self.root / "out" / f"{path.stem}.jpeg"), 3)

    def test_dark_photos_are_corrected_and_metadata_survives(self):
        jobs = [self.make("a.jpg"), self.make("gray.jpg", "L")]
        original = Path(jobs[0].source_path).read_bytes()
        summary, messages = self.run_worker(jobs, auto_exposure=True)
        self.assertEqual(summary.succeeded, 2)
        self.assertTrue(any("exposição +" in text for text in messages))
        for job, mode in zip(jobs, ("RGB", "L")):
            with Image.open(job.destination_path) as image:
                self.assertEqual((image.mode, image.size), (mode, (60, 90)))
                self.assertGreater(np.asarray(image).mean(), 24)
                self.assertEqual(image.getexif().get(272), "CamX")
                self.assertEqual(image.getexif().get(18246), 3)
        self.assertEqual(Path(jobs[0].source_path).read_bytes(), original)

    def test_disabled_option_does_not_touch_the_light(self):
        job = self.make("a.jpg")
        with patch("workers.measure_light") as measure:
            self.run_worker([job])
        measure.assert_not_called()
        with Image.open(job.destination_path) as image:
            self.assertAlmostEqual(np.asarray(image).mean(), 18, delta=1)

    def test_failed_analysis_still_exports(self):
        job = self.make("a.jpg")
        with patch("workers.measure_light", side_effect=RuntimeError("model")):
            summary, messages = self.run_worker([job], auto_exposure=True)
        self.assertEqual(summary.succeeded, 1)
        self.assertTrue(any("luz não analisada" in text for text in messages))


if __name__ == "__main__":
    unittest.main()
