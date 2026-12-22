import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import QThread, Signal

import auto_exposure
import export_service
from export_service import (
    ExportBatchSummary,
    ExportResult,
    export_job,
    measure_light,
)
from formats import RAW_EXTENSIONS

MAX_EXPORT_THREADS = 4  # Medido: acima disso o ganho é desprezível.
RAW_BYTES_PER_THREAD = 2 * 1024 ** 3


def export_thread_count(jobs):
    count = min(MAX_EXPORT_THREADS, os.cpu_count() or 1, max(1, len(jobs)))
    if any(job.source_path.lower().endswith(RAW_EXTENSIONS) for job in jobs):
        # Revelar RAW consome muita memória; limita conforme a RAM instalada.
        try:
            memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
            count = min(count, max(1, memory // RAW_BYTES_PER_THREAD))
        except (AttributeError, OSError, ValueError):
            count = min(count, 2)
    return int(count)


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

    def _export(self, job, correction):
        """Retorna None quando o cancelamento chegou antes do início."""
        if self._cancel_requested.is_set():
            return None
        try:
            if correction:
                return export_job(job, self.options, correction)
            return export_job(job, self.options)
        except Exception as exc:
            return ExportResult(job, False, error=str(exc))

    def _measure(self, job):
        if self._cancel_requested.is_set():
            return None
        try:
            return measure_light(job.source_path)
        except Exception as exc:
            return exc

    def _light_corrections(self, executor):
        """Mede o lote inteiro antes, para manter as sequências coerentes."""
        if not self.options.auto_exposure:
            return {}
        total = len(self.jobs)
        self.progress.emit(0, total, "🔆 Analisando a luz das fotos...")
        measures = {}
        for index, measure in enumerate(executor.map(self._measure, self.jobs)):
            if isinstance(measure, Exception):
                name = os.path.basename(self.jobs[index].source_path)
                self.progress.emit(
                    index + 1, total, f"⚠️ {name}: luz não analisada ({measure})"
                )
                continue
            if measure is not None:
                measures[index] = measure
            self.progress.emit(index + 1, total, "")

        strength = auto_exposure.STRENGTHS.get(self.options.exposure_strength, 1.0)
        return {
            index: correction.scaled(strength)
            for index, correction in auto_exposure.decide_all(measures).items()
        }

    def run(self):
        total = len(self.jobs)
        results = [None] * total
        done = 0
        # O registro de formatos do Pillow é preguiçoso; faz antes das threads.
        if export_service.Image is not None:
            export_service.Image.init()

        with ThreadPoolExecutor(export_thread_count(self.jobs)) as executor:
            corrections = self._light_corrections(executor)
            futures = {
                executor.submit(self._export, job, corrections.get(index)): index
                for index, job in enumerate(self.jobs)
            }
            for future in as_completed(futures):
                result = future.result()
                if result is None:
                    continue
                index = futures[future]
                results[index] = result
                done += 1
                self._report(result, done, total, corrections.get(index))

        summary = ExportBatchSummary(
            results=[result for result in results if result is not None],
        )
        summary.cancelled = len(summary.results) < total
        self.completed.emit(summary)

    def _report(self, result, done, total, correction=None):
        filename = os.path.basename(result.job.destination_path)
        if not result.success:
            self.progress.emit(done, total, f"FALHA: {filename} - {result.error}")
            return
        light = f" (luz: {correction.describe()})" if correction is not None else ""
        self.progress.emit(
            done, total, f"Processado: {done}/{total} - {filename}{light}"
        )
        for warning in result.warnings:
            self.progress.emit(done, total, f"⚠️ {filename}: {warning}")


class BackgroundCall(QThread):
    """Executa uma função fora da thread da interface e guarda o resultado."""

    def __init__(self, function, parent=None):
        super().__init__(parent)
        self.function = function
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.function()
        except Exception as exc:
            self.error = exc
