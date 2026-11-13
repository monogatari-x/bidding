"""Per-generation progress and bounded recovery, isolated between request threads."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
import logging
import time

logger = logging.getLogger(__name__)
CURRENT = ContextVar('chapter_generation_runtime', default=None)


@dataclass
class Runtime:
    callback: object = None
    job_id: str | None = None
    repair_calls: int = 0
    repair_started: float | None = None
    repair_blocks: dict = field(default_factory=dict)


@contextmanager
def scope(callback=None, *, job_id=None):
    state = Runtime(callback=callback, job_id=job_id)
    token = CURRENT.set(state)
    try:
        yield state
    finally:
        CURRENT.reset(token)


def progress(stage, **detail):
    state = CURRENT.get()
    if state and state.callback:
        try:
            state.callback({'stage': stage, **detail})
        except Exception:
            logger.exception('Cannot persist generation progress job=%s', state.job_id)
    logger.info('generation stage=%s detail=%s', stage, detail)


def job_id():
    state = CURRENT.get()
    return state.job_id if state else None


def chapter_scope(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        if CURRENT.get() is not None:
            return function(*args, **kwargs)
        with scope():
            return function(*args, **kwargs)
    return wrapped


def claim_repair(block_ids):
    """Recovery bounds are latency controls, never authorization or spend limits.

    Across evidence/style/professional passes, at most six batches and two
    attempts touching a block; remaining failures stay visible for review.
    """
    state = CURRENT.get()
    if state is None:
        return True  # standalone repair tools retain their existing contract
    if state.repair_started is None:
        state.repair_started = time.monotonic()
    if state.repair_calls >= 6 or time.monotonic() - state.repair_started >= 300:
        return False
    if any(state.repair_blocks.get(bid, 0) >= 2 for bid in block_ids):
        return False
    state.repair_calls += 1
    for bid in block_ids:
        state.repair_blocks[bid] = state.repair_blocks.get(bid, 0) + 1
    return True
