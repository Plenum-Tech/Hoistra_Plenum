"""The same thing raised again is the same queue item, brought up to date.

Every engine that calls enqueue_approval runs on a schedule and re-raises whatever is still
true. Until 21 Dec 2026 each run added a row: Plenum Technologies held 2,771 pending items
for about 1,100 things - "Vendor blocked - SafeLift Engineering" seventy times - and Home's
"Decisions owed to you" read 1,297. These pin what counts as the same thing. No database.
"""
from __future__ import annotations

from uuid import uuid4

from sqlalchemy.dialects import postgresql

from src.models import ApprovalsQueueItem
from src.shared import approvals


class _Session:
    """Answers the twin lookup with `waiting` and records what was added."""

    def __init__(self, waiting=None) -> None:
        self.waiting = waiting
        self.statements: list = []
        self.added: list = []

    async def execute(self, stmt, *a, **k):
        self.statements.append(stmt)
        waiting = self.waiting

        class _R:
            def scalars(self):
                return self

            def first(self):
                return waiting

        return _R()

    def add(self, row) -> None:
        self.added.append(row)

    async def flush(self) -> None:
        return None

    def items(self) -> list:
        return [r for r in self.added if isinstance(r, ApprovalsQueueItem)]

    def audits(self) -> list:
        return [r for r in self.added if not isinstance(r, ApprovalsQueueItem)]

    def lookup_sql(self) -> str:
        return " ".join(str(self.statements[0].compile(dialect=postgresql.dialect())).split())

    def lookup_params(self) -> set:
        return set(self.statements[0].compile(dialect=postgresql.dialect()).params.values())


ORG, VENDOR, CERT = uuid4(), uuid4(), str(uuid4())


def _block(**over):
    kw = dict(
        source_feature="A", item_type="block_ack", severity="Critical", organization_id=ORG,
        summary="Vendor blocked — SafeLift Engineering (Contractors' Public Liability Insurance)",
        payload={"block_state": "Blocked"}, related_entity_type="vendor", related_entity_id=VENDOR,
    )
    kw.update(over)
    return kw


async def test_the_first_time_a_thing_is_raised_it_is_added():
    s = _Session(waiting=None)
    item = await approvals.enqueue_approval(s, **_block())
    assert s.items() == [item] and item.status == "pending"
    assert [a.action_type for a in s.audits()] == ["approvals_queue.enqueue"]


async def test_raised_again_it_is_the_item_already_waiting_not_a_second_one():
    waiting = ApprovalsQueueItem(id=uuid4(), status="pending", severity="Critical",
                                 summary="old words", payload={})
    s = _Session(waiting=waiting)
    item = await approvals.enqueue_approval(s, **_block())
    assert item is waiting, "the caller links tokens and anomalies to what comes back"
    assert s.items() == [], "no second row"
    assert waiting.summary.startswith("Vendor blocked") and waiting.payload == {"block_state": "Blocked"}
    assert s.audits() == [], "the same thing still being true is not an event"


async def test_what_was_recorded_on_the_item_since_survives_the_refresh():
    waiting = ApprovalsQueueItem(id=uuid4(), status="pending", severity="Critical", summary="x",
                                 payload={"block_state": "Blocked", "seen_by": "pm@example.com"})
    s = _Session(waiting=waiting)
    await approvals.enqueue_approval(s, **_block(payload={"block_state": "Blocked", "days": 9}))
    assert waiting.payload == {"block_state": "Blocked", "seen_by": "pm@example.com", "days": 9}


async def test_an_item_whose_email_went_out_is_not_overwritten():
    # It stays pending until decided and is the record of what was sent; the lookup leaves it out.
    s = _Session()
    await approvals.enqueue_approval(s, **_block())
    sql, params = s.lookup_sql(), s.lookup_params()
    assert "coalesce((plenum_cafm.approvals_queue_items.payload ->> " in sql
    assert {"email_sent", "false", "true"} <= {p for p in params if isinstance(p, str)}


async def test_a_change_of_severity_is_recorded():
    waiting = ApprovalsQueueItem(id=uuid4(), status="pending", severity="Medium", summary="x", payload={})
    s = _Session(waiting=waiting)
    await approvals.enqueue_approval(s, **_block(severity="Critical"))
    assert waiting.severity == "Critical"
    assert [a.action_type for a in s.audits()] == ["approvals_queue.severity_changed"]
    assert s.audits()[0].detail["was"] == "Medium"


async def test_only_a_pending_item_about_the_same_subject_is_a_twin():
    s = _Session()
    await approvals.enqueue_approval(s, **_block())
    sql, params = s.lookup_sql(), s.lookup_params()
    assert "approvals_queue_items.status = " in sql and "pending" in params
    assert "approvals_queue_items.related_entity_id = " in sql and VENDOR in params
    assert "approvals_queue_items.organization_id = " in sql and ORG in params
    assert "approvals_queue_items.item_type = " in sql and "block_ack" in params


async def test_with_no_certificate_named_the_words_decide():
    # Two flags on one invoice carry the line and the amount in their words: two items.
    s = _Session()
    await approvals.enqueue_approval(s, **_block(item_type="invoice_flag",
                                                summary="Invoice INV-1 line flagged £122.10"))
    assert "approvals_queue_items.summary = " in s.lookup_sql()
    assert "Invoice INV-1 line flagged £122.10" in s.lookup_params()


async def test_a_certificate_notice_is_one_notice_whatever_the_day_count_says():
    # "-5 days remaining" on Monday and "-8 days remaining" on Thursday: the same notice.
    s = _Session()
    await approvals.enqueue_approval(s, **_block(
        item_type="alert", summary="Lapsed: Fire Alarm System Service Certificate — -8 days remaining",
        payload={"certificate_id": CERT, "days_to_expiry": -8}))
    sql = s.lookup_sql()
    assert "approvals_queue_items.payload ->> " in sql and CERT in s.lookup_params()
    assert "approvals_queue_items.summary = " not in sql, "the words change daily and must not split it"


async def test_an_item_with_no_company_or_subject_matches_only_its_like():
    s = _Session()
    await approvals.enqueue_approval(s, **_block(organization_id=None, related_entity_type=None,
                                                related_entity_id=None))
    sql = s.lookup_sql()
    assert "approvals_queue_items.organization_id IS NULL" in sql
    assert "approvals_queue_items.related_entity_id IS NULL" in sql
