"""What one person has archived from their decision queue (migrations/queue_archives.sql).

The queue itself is put together in the browser from three reads (approvals, energy anomalies,
maintenance decisions), so this keeps only the person's own list of what they put away: the key
of the thing and the priority it had. The item is never changed - it stays pending for everyone
else - and the browser shows it again if it becomes more urgent than it was when archived.

Every statement names the company and the person. Both writes are audited, so "nobody acted on
this" can be told apart from "somebody put it away".
"""
from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .approvals import PLATFORM_FEATURE, write_audit

PRIORITIES = ("P1", "P2", "P3", "P4")
MAX_KEY = 400
#: One person's list. Far past what anybody archives by hand; a bound, not a page.
MAX_ITEMS = 5000


def _refuse(error: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": error, "message": message}


async def available(session: AsyncSession) -> bool:
    """Whether the table is there: a service can run on a database its migration has not reached."""
    found = await session.execute(text("SELECT to_regclass('plenum_cafm.queue_archives')::text"))
    return found.scalar() is not None


async def _checked(
    session: AsyncSession, organization_id: UUID | None, key: Any
) -> tuple[str, dict[str, Any] | None]:
    wanted = str(key or "").strip()
    if organization_id is None:
        return wanted, _refuse("no_company", "Choose a company first.")
    if not wanted:
        return wanted, _refuse("key_required", "Say which item.")
    if len(wanted) > MAX_KEY:
        return wanted, _refuse("key_too_long", "That is not an item in the decision queue.")
    if not await available(session):
        return wanted, _refuse(
            "not_available", "Archiving is not switched on for this database yet.")
    return wanted, None


async def list_archived(
    session: AsyncSession, *, organization_id: UUID | None, user_id: UUID
) -> dict[str, Any]:
    if organization_id is None or not await available(session):
        return {"ok": True, "available": False, "items": []}
    rows = (await session.execute(
        text("""
            SELECT item_key AS key, priority, archived_at AS at
              FROM plenum_cafm.queue_archives
             WHERE organization_id = CAST(:org AS uuid) AND user_id = CAST(:user AS uuid)
             ORDER BY archived_at DESC
             LIMIT :lim
        """),
        {"org": str(organization_id), "user": str(user_id), "lim": MAX_ITEMS},
    )).mappings().all()
    return {"ok": True, "available": True, "items": [
        {"key": r["key"], "priority": r["priority"],
         "archived_at": r["at"].isoformat() if r["at"] else None} for r in rows]}


async def archive_item(
    session: AsyncSession, *, organization_id: UUID | None, user_id: UUID, key: Any,
    priority: Any, actor: str | None = None,
) -> dict[str, Any]:
    """Put one item away. Archiving it again records the priority it has now."""
    if organization_id is not None and str(key or "").strip() and priority not in PRIORITIES:
        return _refuse("priority_invalid", "An item's priority is P1, P2, P3 or P4.")
    wanted, refused = await _checked(session, organization_id, key)
    if refused:
        return refused
    await session.execute(
        text("""
            INSERT INTO plenum_cafm.queue_archives
                (id, organization_id, user_id, item_key, priority)
            VALUES (CAST(:id AS uuid), CAST(:org AS uuid), CAST(:user AS uuid), :key, :priority)
            ON CONFLICT (organization_id, user_id, item_key) DO UPDATE
                SET priority = EXCLUDED.priority, archived_at = now()
        """),
        {"id": str(uuid4()), "org": str(organization_id), "user": str(user_id),
         "key": wanted, "priority": priority},
    )
    await write_audit(
        session, actor=actor or str(user_id), action_type="approvals_queue.archive",
        source_feature=PLATFORM_FEATURE, organization_id=organization_id,
        detail={"key": wanted, "priority": priority},
    )
    await session.commit()
    return {"ok": True, "key": wanted, "priority": priority}


async def restore_item(
    session: AsyncSession, *, organization_id: UUID | None, user_id: UUID, key: Any,
    actor: str | None = None,
) -> dict[str, Any]:
    """Bring one item back. Bringing back what was never archived changes nothing."""
    wanted, refused = await _checked(session, organization_id, key)
    if refused:
        return refused
    await session.execute(
        text("""
            DELETE FROM plenum_cafm.queue_archives
             WHERE organization_id = CAST(:org AS uuid) AND user_id = CAST(:user AS uuid)
               AND item_key = :key
        """),
        {"org": str(organization_id), "user": str(user_id), "key": wanted},
    )
    await write_audit(
        session, actor=actor or str(user_id), action_type="approvals_queue.restore",
        source_feature=PLATFORM_FEATURE, organization_id=organization_id, detail={"key": wanted},
    )
    await session.commit()
    return {"ok": True, "key": wanted}
