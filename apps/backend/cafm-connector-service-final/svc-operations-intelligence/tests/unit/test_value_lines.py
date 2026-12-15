"""The Value Ledger's lines (14 Dec 2026): one saving one line, a stage from the record's own
status, and nothing verified without a finance system."""
from src.engines.value_lines import shape_lines


def _by_id(out):
    return {x["id"]: x for x in out["lines"]}


def test_an_anomalys_stage_is_its_status():
    out = shape_lines({"energy": [
        {"id": "a1", "what": "weekend_spike", "meter": "uuid-1", "meter_ref": "M1", "building": "One", "amount": 500, "status": "open"},
        {"id": "a2", "what": "baseline_drift", "building": "One", "amount": 300, "status": "acknowledged"},
        {"id": "a3", "what": "asset_spike", "building": None, "amount": 200, "status": "resolved"},
        {"id": "a4", "what": "x", "amount": 0, "status": "open"},
    ]})
    got = _by_id(out)
    assert [got[k]["stage"] for k in ("EN-a1", "EN-a2", "EN-a3")] == ["detected", "actioned", "realised"]
    assert "EN-a4" not in got, "a line with no money is not a line"
    assert got["EN-a1"]["what"] == "Weekend spike — meter M1"
    assert got["EN-a3"]["where"] == "Building not recorded"
    assert got["EN-a1"]["evidence"] == {"type": "meter", "ref": "M1"}
    assert got["EN-a2"]["what"] == "Baseline drift", "a meter with no number is not named by its uuid"
    assert got["EN-a2"]["evidence"] == {"type": "meter", "ref": "Meter readings"}
    assert all(x["stage"] != "verified" for x in out["lines"])


def test_an_invoice_line_follows_its_decision_and_an_approved_one_is_not_a_saving():
    out = shape_lines({"invoice": [
        {"id": "l1", "what": "Labour", "ref": "INV-1", "amount": 100, "pm_decision": None, "vendor_id": "v1", "mth": "2026-03-01"},
        {"id": "l2", "what": "Parts", "amount": 80, "pm_decision": "challenge", "vendor_id": "v1", "mth": "2026-04-01"},
        {"id": "l3", "what": "Callout", "amount": 60, "pm_decision": "reject", "vendor_id": "v2", "mth": "2026-04-01"},
        {"id": "l4", "what": "Fine", "amount": 999, "pm_decision": "approve", "vendor_id": "v2", "mth": "2026-05-01"},
    ]})
    got = _by_id(out)
    assert [got[k]["stage"] for k in ("INV-l1", "INV-l2", "INV-l3")] == ["detected", "actioned", "realised"]
    assert "INV-l4" not in got
    assert got["INV-l1"]["evidence"] == {"type": "invoice", "ref": "INV-1"}


def test_per_vendor_and_month_the_larger_claim_is_the_line():
    out = shape_lines({
        "invoice": [
            {"id": "l1", "amount": 100, "vendor_id": "v1", "mth": "2026-03-01"},
            {"id": "l2", "amount": 50, "vendor_id": "v1", "mth": "2026-03-01"},
            {"id": "l3", "amount": 40, "vendor_id": "v2", "mth": "2026-03-01"},
        ],
        "variance": [
            {"id": "c1", "amount": 120, "vendor_id": "v1", "mth": "2026-03-01"},   # smaller than 150: dropped
            {"id": "c2", "amount": 90, "vendor_id": "v2", "mth": "2026-03-01"},    # larger than 40: replaces
            {"id": "c3", "amount": 70, "vendor_id": "v3", "mth": "2026-03-01"},    # alone: kept
        ],
    })
    ids = sorted(_by_id(out))
    assert ids == ["INV-l1", "INV-l2", "VAR-c2", "VAR-c3"]
    assert out["merged_overlaps"] == 2
    assert sum(x["amount"] for x in out["lines"]) == 100 + 50 + 90 + 70


def test_capex_is_a_low_confidence_estimate_and_a_dismissed_one_is_gone():
    out = shape_lines({"capex": [
        {"id": "r1", "what": "Repair chiller", "preserved": 9000, "status": "open", "building": "One"},
        {"id": "r2", "what": "Repair AHU", "preserved": 4000, "status": "accepted"},
        {"id": "r3", "what": "Old", "preserved": 1000, "status": "dismissed"},
    ]})
    got = _by_id(out)
    assert got["CAP-r1"]["confidence"] == 1 and got["CAP-r1"]["stage"] == "detected"
    assert got["CAP-r2"]["stage"] == "actioned"
    assert "CAP-r3" not in got


def test_a_source_that_could_not_be_read_is_named_and_the_rest_answer():
    out = shape_lines({"energy": {"error": "no such table"},
                       "invoice": [{"id": "l1", "amount": 10, "vendor_id": "v", "mth": "m"}]})
    assert out["unread"] == ["energy"]
    assert len(out["lines"]) == 1
