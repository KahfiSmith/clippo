"""Shared worker heartbeat for packaged and development processes."""

import time

from sqlalchemy.dialects.sqlite import insert

from .db import WorkerPresence

MAX_HEARTBEAT_AGE = 15


def mark_present(db):
    now = int(time.time())
    db.execute(insert(WorkerPresence).values(id="queue", seen_at=now).on_conflict_do_update(
        index_elements=["id"], set_={"seen_at": now},
    ))


def worker_status(db) -> tuple[bool, int | None]:
    row = db.get(WorkerPresence, "queue")
    seen = row.seen_at if row else None
    return seen is not None and seen > time.time() - MAX_HEARTBEAT_AGE, seen
