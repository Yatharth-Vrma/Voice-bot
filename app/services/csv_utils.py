import csv
import logging
import os
import tempfile
from contextlib import contextmanager
from typing import Iterable

if os.name == "nt":
    import msvcrt
else:
    import fcntl

logger = logging.getLogger(__name__)


def _sanitize_csv_value(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return value.replace("\x00", "")


@contextmanager
def csv_lock(csv_path: str):
    """
    Cross-platform file lock using a dedicated lock file.
    """
    lock_path = f"{csv_path}.lock"
    with open(lock_path, "a+") as lock_file:
        try:
            if os.name == "nt":
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                if os.name == "nt":
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


def safe_write_csv(csv_path: str, fieldnames: Iterable[str], rows: Iterable[dict], encoding: str = "utf-8") -> bool:
    """
    Write CSV data using an atomic replace to avoid truncation/corruption.
    """
    directory = os.path.dirname(csv_path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".csv", dir=directory)
    try:
        with os.fdopen(fd, "w", newline="", encoding=encoding) as tmp_file:
            writer = csv.DictWriter(tmp_file, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                safe_row = {key: _sanitize_csv_value(row.get(key, "")) for key in fieldnames}
                writer.writerow(safe_row)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, csv_path)
        return True
    except Exception as exc:
        logger.error(f"Failed atomic CSV write for {csv_path}: {exc}")
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return False
