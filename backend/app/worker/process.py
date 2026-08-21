"""Take one job off the queue and run it."""

import logging
from datetime import timedelta

from app.investigation import TOPIC
from app.investigation.runner import Runner
from app.resolution import TOPIC as RESOLUTION_TOPIC
from app.resolution.executor import ALERT_AFTER, Executor
from app.resolution.status import Busy
from app.worker.queue import Job, Queue

logger = logging.getLogger("app.worker")

MAX_ATTEMPTS = 3
BUSY_DELAY = timedelta(seconds=2)
MAX_DELAY = timedelta(minutes=5)


async def process_one(queue: Queue, runner: Runner, executor: Executor) -> bool:
    """False when there was nothing to do."""
    if job := await queue.claim(TOPIC):
        await _investigate(queue, runner, job)
    elif job := await queue.claim(RESOLUTION_TOPIC):
        await _resolve(queue, executor, job)
    else:
        return False
    return True


async def _investigate(queue: Queue, runner: Runner, job: Job) -> None:
    investigation_id = job.payload["investigation_id"]
    try:
        if job.attempts > MAX_ATTEMPTS:
            await runner.fail(investigation_id)
            await queue.fail(job, "gave up")
        else:
            await runner.run(investigation_id)
            await queue.complete(job)
    except Busy:
        await queue.retry(job, BUSY_DELAY, "conversation busy", count=False)
    except Exception as error:
        # Type only: messages can carry SQL parameters or customer text.
        logger.exception("job failed", extra={"attempt": job.attempts})
        delay = timedelta(seconds=5 * job.attempts)
        await queue.retry(job, delay, type(error).__name__)


async def _resolve(queue: Queue, executor: Executor, job: Job) -> None:
    """A decision has been made, so this is never given up: only slowed down."""
    try:
        await executor.run(job.payload, job.id)
        await queue.complete(job)
    except Busy:
        await queue.retry(job, BUSY_DELAY, "conversation busy", count=False)
    except Exception as error:
        logger.warning(
            "resolution not finished",
            extra={"attempt": job.attempts, "error_type": type(error).__name__},
        )
        delay = min(timedelta(seconds=30 * job.attempts), MAX_DELAY)
        await queue.retry(job, delay, type(error).__name__)
        if job.attempts >= ALERT_AFTER:
            try:
                await executor.alert(job.payload)
            except Exception as alert_error:
                logger.warning("alert failed", extra={"error_type": type(alert_error).__name__})
