from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tables import ToolExecution


class IdempotencyConflict(Exception):
    """The op_id was already used for a different operation."""


async def execute_once(
    session: AsyncSession,
    *,
    op_id: str,
    tool_name: str,
    customer_id: str,
    request: dict[str, Any],
    effect: Callable[[], Awaitable[dict[str, Any]]],
) -> tuple[dict[str, Any], bool]:
    """Run `effect` at most once per op_id and return `(response, replayed)`.

    The claim, the effect and the stored response share the caller's transaction, so the caller
    must commit, and `effect` must only write through `session`. A concurrent call with the same
    op_id blocks on the unique index until the first transaction ends. This relies on Postgres'
    default READ COMMITTED isolation to then see the committed row.
    """
    claimed_id = await session.scalar(
        insert(ToolExecution)
        .values(
            op_id=op_id,
            tool_name=tool_name,
            customer_id=customer_id,
            status="in_progress",
            request=request,
        )
        .on_conflict_do_nothing(index_elements=[ToolExecution.op_id])
        .returning(ToolExecution.id)
    )

    if claimed_id is None:
        existing = (
            await session.execute(select(ToolExecution).where(ToolExecution.op_id == op_id))
        ).scalar_one()
        same_operation = (
            existing.tool_name == tool_name
            and existing.customer_id == customer_id
            and existing.request == request
        )
        if not same_operation or existing.status != "succeeded":
            raise IdempotencyConflict
        return existing.response, True

    response = await effect()
    await session.execute(
        update(ToolExecution)
        .where(ToolExecution.id == claimed_id)
        .values(status="succeeded", response=response)
    )
    return response, False
