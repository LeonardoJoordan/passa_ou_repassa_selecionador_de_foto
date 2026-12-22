import threading
import unittest
from unittest.mock import patch

from export_service import ExportJob, ExportOptions, ExportResult
from workers import ExportWorker


class ExportWorkerTests(unittest.TestCase):
    def setUp(self):
        self.jobs = [ExportJob(f"{n}.jpg", f"out/{n}.jpeg", 1) for n in range(12)]

    def run_worker(self, export):
        worker = ExportWorker(self.jobs, ExportOptions())
        summaries = []
        worker.completed.connect(summaries.append)
        with (
            patch("workers.export_job", lambda job, options: export(worker, job)),
            patch("workers.export_thread_count", return_value=4),
        ):
            worker.run()
        return summaries[0]

    def test_results_keep_order_and_one_failure_does_not_stop_the_rest(self):
        def export(worker, job):
            if job is self.jobs[3]:
                raise RuntimeError("disk")
            return ExportResult(job, True)

        summary = self.run_worker(export)
        self.assertEqual([result.job for result in summary.results], self.jobs)
        self.assertEqual((summary.succeeded, summary.failed), (11, 1))
        self.assertFalse(summary.cancelled)

    def test_cancel_finishes_started_files_and_skips_the_others(self):
        barrier = threading.Barrier(4)

        def export(worker, job):
            barrier.wait(5)
            worker.request_cancel()
            barrier.wait(5)
            return ExportResult(job, True)

        summary = self.run_worker(export)
        self.assertTrue(summary.cancelled)
        self.assertEqual(summary.succeeded, 4)


if __name__ == "__main__":
    unittest.main()
