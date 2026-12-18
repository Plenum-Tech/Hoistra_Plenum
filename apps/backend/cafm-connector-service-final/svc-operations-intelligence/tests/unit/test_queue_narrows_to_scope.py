"""The decision queue narrowed to the buildings in view keeps only their items (15 Dec 2026).

With a portfolio picked the queue still held every vendor, contract and invoice item of the company
(338 + 45 + 21 of 412): only certificate and anomaly items were placed on a building. Each is placed now:
a work order by its building, an invoice by its invoice's building (else its vendor), a vendor or a
contract by the vendor's footprint on the buildings in view, and a subject-less company figure not at all.
"""
import asyncio
from types import SimpleNamespace
from uuid import UUID, uuid4

from src.shared import approvals as A

IN, OUT = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
ORG = UUID(int=7)


class _Rows:
    def __init__(self, rows): self._rows = rows
    def mappings(self): return self
    def all(self): return self._rows


class _Session:
    """Answers each lookup _queue_placements makes, by the table it reads."""
    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "work_orders WHERE id" in sql:
            return _Rows([{"id": "wo-in", "b": IN}, {"id": "wo-out", "b": OUT}])
        if "FROM plenum_cafm.invoices WHERE invoice_ref" in sql:
            return _Rows([{"o": str(ORG), "r": "INV-IN", "b": IN}, {"o": str(ORG), "r": "INV-OUT", "b": OUT}])
        if "contract_sla_parameters" in sql:
            return _Rows([{"id": "p-in", "v": "v-in"}, {"id": "p-out", "v": "v-out"}])
        if "SELECT DISTINCT v.vendor_id" in sql:
            assert params == {"qb": [IN]}
            return _Rows([{"v": "v-in"}])
        raise AssertionError("unexpected query: " + sql[:80])


def _item(t, subject=None, **payload):
    return SimpleNamespace(id=uuid4(), related_entity_type=t, related_entity_id=subject, payload=payload, organization_id=ORG)


SCOPE = SimpleNamespace(building_ids=(UUID(IN),), restricted=True, allows_building=lambda b: str(b) == IN)


def test_every_item_is_placed_on_the_buildings_in_view():
    items = {
        "wo in": _item("work_order", "wo-in"), "wo out": _item("work_order", "wo-out"),
        "invoice in": _item("invoice", "x", invoice_ref="INV-IN", vendor_id="v-out"),
        "invoice out": _item("invoice", "y", invoice_ref="INV-OUT", vendor_id="v-in"),
        "invoice unknown, vendor in": _item("invoice", "z", invoice_ref="INV-NONE", vendor_id="v-in"),
        "vendor in": _item("vendor", "v-in"), "vendor out": _item("vendor", "v-out"),
        "contract in": _item("contract_sla_parameters", "p-in"), "contract out": _item("contract_sla_parameters", "p-out"),
        "company figure": _item(None),
    }
    placed = asyncio.run(A._queue_placements(_Session(), list(items.values()), SCOPE))
    shown = {k for k, i in items.items() if placed.get(str(i.id))}
    assert shown == {"wo in", "invoice in", "invoice unknown, vendor in", "vendor in", "contract in"}
    # Every one of these types has an answer; the caller decides nothing for them.
    assert set(placed) == {str(i.id) for i in items.values()}
