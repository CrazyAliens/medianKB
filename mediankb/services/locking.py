"""Process-wide write lock for the SQLite demo backend.

SQLite allows one writer at a time. WAL + ``busy_timeout`` already cover the
database side; this reentrant lock additionally serialises the
read-modify-write sequences in the service layer (replace document, delete,
chat record insert) inside one process. It is not a distributed lock.
"""

from __future__ import annotations

import threading

WRITE_LOCK = threading.RLock()
