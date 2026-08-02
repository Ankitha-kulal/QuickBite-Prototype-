from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tables import AuditLog


def record_audit(
    session: AsyncSession,
    *,
    customer_id: str,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict[str, Any] | None = None,
    actor: tuple[str, str] | None = None,
) -> None:
    """Add to the audit log in the current transaction. No PII in `details`.

    The actor is the customer unless `actor` gives (type, id).
    """
    actor_type, actor_id = actor or ("customer", customer_id)
    session.add(
        AuditLog(
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
        )
    )
