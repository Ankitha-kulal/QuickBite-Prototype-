from typing import Annotated

from fastapi import Depends, Header, HTTPException

from app.db.session import SessionDep
from app.models.services import OP_ID_PATTERN
from app.models.tables import Customer


async def current_customer_id(
    session: SessionDep,
    x_customer_id: Annotated[str | None, Header()] = None,
) -> str:
    """Caller identity.

    The mock services trust this header because only our own tool client is meant to call them.
    They must never be reachable from outside the local stack.
    """
    if not x_customer_id or await session.get(Customer, x_customer_id) is None:
        raise HTTPException(status_code=401, detail="Unknown customer")
    return x_customer_id


CustomerId = Annotated[str, Depends(current_customer_id)]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", pattern=OP_ID_PATTERN)]
