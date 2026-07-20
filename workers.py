import os
import threading

from PySide6.QtCore import QThread, Signal

from export_service import ExportBatchSummary, export_job


class ExportWorker(QThread):
    progress = Signal(int, int, str)
    completed = Signal(object)

    def __init__(self, jobs, options, parent=None):
        super().__init__(parent)
        self.jobs = list(jobs)
        self.options = options
        self._cancel_requested = threading.Event()

    def request_cancel(self):
        self._cancel_requested.set()

    def run(self):
        summary = ExportBatchSummary()
        total = len(self.jobs)

        for index, job in enumerate(self.jobs, 1):
            if self._cancel_requested.is_set():
                summary.cancelled = True
                break

            self.progress.emit(
                index - 1,
                total,
                f"Convertendo para JPEG: {job.source_path}",
            )
            result = export_job(job, self.options)
            summary.results.append(result)

            filename = os.path.basename(result.job.destination_path)
            if result.success:
                self.progress.emit(index, total, f"Processado: {index}/{total} - {filename}")
                for warning in result.warnings:
                    self.progress.emit(index, total, f"⚠️ {filename}: {warning}")
            else:
                self.progress.emit(index, total, f"FALHA: {filename} - {result.error}")

        if self._cancel_requested.is_set() and len(summary.results) < total:
            summary.cancelled = True
        self.completed.emit(summary)
