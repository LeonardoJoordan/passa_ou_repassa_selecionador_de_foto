"""Persistência das classificações, separada por pasta de fotos.

Os dados ficam na área de dados do usuário, nunca junto das fotos: cartões de
memória podem ser somente leitura. Tamanho e data de modificação identificam
cada arquivo, porque câmeras reutilizam nomes como DSC_0001 no mesmo caminho.
"""

import hashlib
import json
import os
import tempfile
from pathlib import Path

MTIME_TOLERANCE_SECONDS = 2.0  # Resolução do FAT, comum em cartões de memória.


class RatingStore:
    def __init__(self, directory):
        self.directory = Path(directory)

    def load(self, paths):
        """Retorna {caminho: nota} para os arquivos que continuam os mesmos."""
        by_folder = {}
        for path in paths:
            folder, name = os.path.split(path)
            by_folder.setdefault(folder, {})[name] = path

        ratings = {}
        for folder, files in by_folder.items():
            for name, entry in self._read(folder).items():
                path = files.get(name)
                if path is not None and self._matches(path, entry):
                    ratings[path] = entry["rating"]
        return ratings

    def save(self, changes):
        """Grava {caminho: nota}; nota 0 remove. Lança OSError se falhar."""
        by_folder = {}
        for path, rating in changes.items():
            folder, name = os.path.split(path)
            by_folder.setdefault(folder, {})[name] = (path, rating)

        for folder, files in by_folder.items():
            entries = self._read(folder)
            for name, (path, rating) in files.items():
                if not rating:
                    entries.pop(name, None)
                    continue
                try:
                    info = os.stat(path)
                except FileNotFoundError:
                    entries.pop(name, None)
                    continue
                entries[name] = {
                    "rating": rating,
                    "size": info.st_size,
                    "mtime": info.st_mtime,
                }
            self._write(folder, entries)

    def _file_for(self, folder):
        key = os.path.normcase(os.path.abspath(folder))
        digest = hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()
        return self.directory / f"{digest[:32]}.json"

    def _read(self, folder):
        try:
            data = json.loads(self._file_for(folder).read_text(encoding="utf-8"))
            return {
                name: entry
                for name, entry in data["ratings"].items()
                if entry["rating"] in (1, 2, 3, 4, 5)
                and isinstance(entry["size"], int)
                and isinstance(entry["mtime"], (int, float))
            }
        except FileNotFoundError:
            return {}
        except (ValueError, KeyError, TypeError, AttributeError):
            return {}  # Arquivo danificado: recomeça sem impedir o uso.

    def _write(self, folder, entries):
        target = self._file_for(folder)
        if not entries:
            target.unlink(missing_ok=True)
            return

        self.directory.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump({"version": 1, "folder": folder, "ratings": entries}, stream)
            os.replace(temporary, target)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    @staticmethod
    def _matches(path, entry):
        try:
            info = os.stat(path)
        except OSError:
            return False
        return (
            info.st_size == entry["size"]
            and abs(info.st_mtime - entry["mtime"]) <= MTIME_TOLERANCE_SECONDS
        )
