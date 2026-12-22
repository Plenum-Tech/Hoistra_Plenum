"""Three sample lines in the Value Ledger's Realised stage, for the test company (21 Dec 2026).

The Realised card read nought because nothing had been recorded as finished, so the stage, its
"Send to finance" step and the QBR summary could not be looked at with anything in them. Bala
asked for the sample lines of the Hoistra v2 prototype to be put there:

    SLA credits · 6 missed P2 windows        Meridian Lifts   CN-0193         £2,100
    Boiler time-clock drift corrected        Town Hall        MPRN 7731       £9,200
    LOLER lapse avoided on Lift Asset-4471   Bishopsgate      LOLER-4471-26   £85k

A ledger line is a real record read at its own status (svc-operations-intelligence,
engines/value_lines.py), so each sample is written as the record that line is read from:

  * the boiler line is an energy finding marked resolved - on Manchester Town Hall (B-303), the
    company's Town Hall. That building has no meter, so the finding names none: it is a line of
    its own and no scan is affected by it;
  * the SLA credit is an invoice line flagged and rejected - on Apex Lifts, because the company
    has no vendor called Meridian Lifts and a vendor is not invented for one line.

  * the LOLER line is a risk a person records (plenum_cafm.value_risk_lines, added the same day
    because nothing computes a penalty avoided) - on Bishopsgate Tower (B-301), recorded as
    removed. Its basis says the figure is the prototype's sample, because it is: nobody has
    stated an exposure for that lift. It is written only where that table exists.

The compliance register does not agree with the LOLER sample: the report on file for that lift
(LOLER-B-301-4471) expired on 18 Oct 2026 and no renewal is on file. The sample is written as
given; it is not evidence that the certificate was renewed.

What cannot be made to match the sample: the energy line's confidence (every measured energy
line is High) and the invoice line's owner (an invoice line's owner is read from a user id,
and no person is recorded as having decided this one).

Every row carries ``seed = value-ledger-realised`` and ``synthetic = true`` and has a fixed id,
so a re-run changes nothing and ``--remove`` takes exactly these rows away. Dry run by default;
hoistra_test only.

    python db/tools/seed_value_ledger_realised.py            # say what would be written
    python db/tools/seed_value_ledger_realised.py --apply
    python db/tools/seed_value_ledger_realised.py --remove --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SEED = "value-ledger-realised"
NS = uuid.UUID("6f0f3c0e-8a51-4f0b-9a55-21d2c0de1ed6")
ANOMALY_ID = uuid.uuid5(NS, "boiler-time-clock-drift")
LINE_ID = uuid.uuid5(NS, "sla-credits-cn-0193")
RISK_ID = uuid.uuid5(NS, "loler-lapse-avoided-4471")
RISK_BUILDING_CODE = "B-301"     # Bishopsgate Tower
VERIFICATION_ID = uuid.uuid5(NS, "sla-credits-cn-0193-verification")  # names no verification

BUILDING_CODE = "B-303"          # Manchester Town Hall
VENDOR = "Apex Lifts"
DETECTED = datetime(2026, 11, 9, 8, 0, tzinfo=timezone.utc)
RESOLVED = datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc)
BILLED = datetime(2026, 11, 24, 9, 0, tzinfo=timezone.utc)
DECIDED = datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc)


async def main() -> None:
    import asyncpg

    from _env import hoistra_test_dsn

    ap = argparse.ArgumentParser()
    ap.add_argument("--org-name", default="Plenum Technologies")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--remove", action="store_true")
    args = ap.parse_args()

    dsn = hoistra_test_dsn()
    assert dsn.split("?")[0].endswith("/hoistra_test"), "this tool writes to hoistra_test only"
    dsn = dsn.replace("postgresql+asyncpg://", "postgresql://").replace("?ssl=", "?sslmode=").replace("&ssl=", "&sslmode=")
    con = await asyncpg.connect(dsn)
    try:
        assert await con.fetchval("SELECT current_database()") == "hoistra_test"
        org = await con.fetchval("SELECT id FROM plenum_cafm.organizations WHERE name = $1", args.org_name)
        assert org, f"no company called {args.org_name}"
        building = await con.fetchrow(
            "SELECT building_id FROM plenum_cafm.buildings b "
            "WHERE organization_id = $1 AND to_jsonb(b) ->> 'building_code' = $2", org, BUILDING_CODE)
        vendor = await con.fetchrow(
            "SELECT id FROM plenum_cafm.vendors v WHERE organization_id = $1 "
            "AND COALESCE(to_jsonb(v) ->> 'vendor_name', to_jsonb(v) ->> 'name') = $2", org, VENDOR)
        risk_building = await con.fetchrow(
            "SELECT building_id FROM plenum_cafm.buildings b "
            "WHERE organization_id = $1 AND to_jsonb(b) ->> 'building_code' = $2", org, RISK_BUILDING_CODE)
        assert building and vendor and risk_building, "a building or the vendor is not in this company"
        has_risk = await con.fetchval("SELECT to_regclass('plenum_cafm.value_risk_lines') IS NOT NULL")
        has_actor = await con.fetchval(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = 'plenum_cafm' "
            "AND table_name = 'energy_anomalies' AND column_name = 'acted_by'")
        have = (await con.fetchval("SELECT count(*) FROM plenum_cafm.energy_anomalies WHERE id = $1", ANOMALY_ID),
                await con.fetchval("SELECT count(*) FROM plenum_cafm.invoice_lines WHERE id = $1", LINE_ID))
        print(f"company {args.org_name} · building {BUILDING_CODE} · vendor {VENDOR}")
        risk_there = await con.fetchval("SELECT count(*) FROM plenum_cafm.value_risk_lines WHERE id = $1", RISK_ID) if has_risk else 0
        print(f"already there: energy finding {have[0]}, invoice line {have[1]}, risk line {risk_there} · "
              f"who-decided column: {'yes' if has_actor else 'NO'} · risk table: {'yes' if has_risk else 'NO'}")

        if args.remove:
            print("would remove" if not args.apply else "removing", "the seeded rows")
            if args.apply:
                async with con.transaction():
                    await con.execute("SET LOCAL lock_timeout = '5s'")
                    a = await con.execute("DELETE FROM plenum_cafm.energy_anomalies WHERE id = $1 AND detail_json ->> 'seed' = $2", ANOMALY_ID, SEED)
                    b = await con.execute("DELETE FROM plenum_cafm.invoice_lines WHERE id = $1 AND raw_metadata ->> 'seed' = $2", LINE_ID, SEED)
                    c = (await con.execute("DELETE FROM plenum_cafm.value_risk_lines WHERE id = $1 AND raw_metadata ->> 'seed' = $2", RISK_ID, SEED)
                         if has_risk else "no table")
                print("energy finding:", a, "· invoice line:", b, "· risk line:", c)
            return

        note = "Boiler time-clock drift corrected · 2 of 4 weeks of readings in"
        print("energy finding  schedule_mismatch · Manchester Town Hall · £9,200 · resolved by J. Moore ·", note)
        print("invoice line    SLA credits · 6 missed P2 windows · Apex Lifts · CN-0193 · £2,100 · rejected (credit note received)")
        print("risk line       LOLER lapse avoided on Lift Asset-4471 · Bishopsgate Tower · LOLER-4471-26 · £85,000 · removed"
              if has_risk else "not written     LOLER lapse avoided, £85k: the risk table is not there yet")
        if not args.apply:
            print("dry run: nothing written. --apply to write.")
            return
        assert has_actor, "the who-decided column is not there yet: roll the build that adds it first"

        meta = {"seed": SEED, "synthetic": True, "from": "Hoistra v2 prototype sample line"}
        async with con.transaction():
            await con.execute("SET LOCAL lock_timeout = '5s'")
            await con.execute(
                """
                INSERT INTO plenum_cafm.energy_anomalies
                    (id, organization_id, building_id, anomaly_type, detected_at, window_start, window_end,
                     financial_gbp, currency, detail_json, status, pm_action, pm_reason, acted_at, acted_by,
                     created_at, updated_at)
                VALUES ($1, $2, $3, 'schedule_mismatch', $4::timestamptz, $4::timestamptz - interval '35 days',
                        $4::timestamptz, 9200, 'GBP', $5::jsonb, 'resolved', 'resolve', $6,
                        $7::timestamptz, 'J. Moore', $4::timestamptz, $7::timestamptz)
                ON CONFLICT (id) DO UPDATE SET
                    status = EXCLUDED.status, pm_action = EXCLUDED.pm_action, pm_reason = EXCLUDED.pm_reason,
                    acted_at = EXCLUDED.acted_at, acted_by = EXCLUDED.acted_by,
                    financial_gbp = EXCLUDED.financial_gbp, detail_json = EXCLUDED.detail_json,
                    updated_at = EXCLUDED.updated_at
                """,
                ANOMALY_ID, org, building["building_id"], DETECTED,
                json.dumps({**meta, "impact": "Heating running outside the occupied schedule"}), note, RESOLVED)
            await con.execute(
                """
                INSERT INTO plenum_cafm.invoice_lines
                    (id, invoice_verification_id, organization_id, vendor_id, invoice_ref, line_no, line_ref,
                     description, line_total, match_status, discrepancy_code, discrepancy_text, delta_gbp,
                     adversary_reviewed, pm_decision, pm_decided_at, pm_note, raw_metadata, created_at, updated_at)
                VALUES ($1, $2, $3, $4, 'CN-0193', 1, 'CN-0193-1',
                        'SLA credits · 6 missed P2 windows', 2100, 'flagged', 'sla_credit',
                        'Six P2 response windows missed; the contract credits each one.', 2100,
                        false, 'reject', $5::timestamptz, 'Credit note received', $6::jsonb,
                        $7::timestamptz, $5::timestamptz)
                ON CONFLICT (id) DO UPDATE SET
                    pm_decision = EXCLUDED.pm_decision, pm_decided_at = EXCLUDED.pm_decided_at,
                    pm_note = EXCLUDED.pm_note, delta_gbp = EXCLUDED.delta_gbp,
                    raw_metadata = EXCLUDED.raw_metadata, updated_at = EXCLUDED.updated_at
                """,
                LINE_ID, VERIFICATION_ID, org, vendor["id"], DECIDED, json.dumps(meta), BILLED)
            if has_risk:
                await con.execute(
                    """
                    INSERT INTO plenum_cafm.value_risk_lines
                        (id, organization_id, building_id, title, evidence_ref, amount_gbp, basis, status,
                         outcome_note, recorded_by, recorded_at, decided_by, decided_at, raw_metadata,
                         created_at, updated_at)
                    VALUES ($1, $2, $3, 'LOLER lapse avoided on Lift Asset-4471', 'LOLER-4471-26', 85000,
                            'Sample exposure figure from the Hoistra v2 prototype (test data)', 'realised',
                            'Certificate renewed', 'Aasim', $4::timestamptz, 'Aasim', $5::timestamptz,
                            $6::jsonb, $4::timestamptz, $5::timestamptz)
                    ON CONFLICT (id) DO UPDATE SET
                        status = EXCLUDED.status, outcome_note = EXCLUDED.outcome_note,
                        amount_gbp = EXCLUDED.amount_gbp, basis = EXCLUDED.basis,
                        decided_by = EXCLUDED.decided_by, decided_at = EXCLUDED.decided_at,
                        raw_metadata = EXCLUDED.raw_metadata, updated_at = EXCLUDED.updated_at
                    """,
                    RISK_ID, org, risk_building["building_id"], BILLED, DECIDED, json.dumps(meta))
        print("written:", 3 if has_risk else 2, "rows")
    finally:
        await con.close()


if __name__ == "__main__":
    asyncio.run(main())
