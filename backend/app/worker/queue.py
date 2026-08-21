"""The Queue interface, implemented on the Postgres outbox table so SQS can replace it."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.tables import OutboxMessage

# A job claimed by a worker that died becomes claimable again after this.
VISIBILITY_TIMEOUT = timedelta(minutes=5)


@dataclass(frozen=True)
class Job:
    id: int
    payload: dict[str, Any]
    attempts: int


class Queue(Protocol):
    def publish(self, session: AsyncSession, topic: str, payload: dict[str, Any]) -> None:
        """Enqueue as part of the caller's transaction."""

    async def claim(self, topic: str) -> Job | None: ...

    async def complete(self, job: Job) -> None: ...

    async def retry(
        self, job: Job, delay: timedelta, error: str, *, count: bool = True
    ) -> None: ...

    async def fail(self, job: Job, error: str) -> None: ...


def publish(session: AsyncSession, topic: str, payload: dict[str, Any]) -> None:
    session.add(OutboxMessage(topic=topic, payload=payload))


class PostgresQueue:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    publish = staticmethod(publish)

    async def claim(self, topic: str) -> Job | None:
        async with self._sessions() as session, session.begin():
            message = await session.scalar(
                select(OutboxMessage)
                .where(
                    OutboxMessage.topic == topic,
                    or_(OutboxMessage.status == "pending", OutboxMessage.status == "processing"),
                    OutboxMessage.available_at <= func.now(),
                )
                .order_by(OutboxMessage.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if message is None:
                return None
            message.status = "processing"
            message.attempts += 1
            message.available_at = func.now() + VISIBILITY_TIMEOUT
            return Job(message.id, message.payload, message.attempts)

    async def _set(self, job: Job, **values: Any) -> None:
        async with self._sessions() as session, session.begin():
            await session.execute(
                update(OutboxMessage).where(OutboxMessage.id == job.id).values(**values)
            )

    async def complete(self, job: Job) -> None:
        await self._set(job, status="done", processed_at=func.now())

    async def retry(self, job: Job, delay: timedelta, error: str, *, count: bool = True) -> None:
        await self._set(
            job,
            status="pending",
            available_at=func.now() + delay,
            last_error=error,
            attempts=job.attempts if count else job.attempts - 1,
        )

    async def fail(self, job: Job, error: str) -> None:
        await self._set(job, status="failed", processed_at=func.now(), last_error=error)
