-- A risk somebody put a figure on, and whether it has been removed.
--
-- The Value Ledger has a "Penalties · insurance" category and, until now, one thing to put in
-- it: the NYC LL97 penalty, which a rating computes. Everything else of that kind - a lift that
-- would have run without its LOLER report, an insurer's exposure on a lapsed certificate - is
-- not computed by anything. No register prices a certificate that did not lapse, and no pack
-- holds a penalty figure, so the platform cannot derive such a line and must not invent one.
--
-- So a person records it: what the risk is, on which building, the amount, and WHERE THE
-- FIGURE COMES FROM, which is required - an amount with no basis is not a line. The stage is
-- the record's own status, like every other ledger line: detected (the risk stands), actioned
-- (somebody is dealing with it), realised (it is removed, with a note of what removed it).
-- Who recorded it and who decided it are kept beside it.
--
-- Bounded to a company and a building like every other table: organization_id and building_id
-- are both required, so the usual scope reads apply and nothing here is company-wide.
-- Additive and idempotent.
CREATE TABLE IF NOT EXISTS plenum_cafm.value_risk_lines (
    id              uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    building_id     uuid NOT NULL,
    title           text NOT NULL,
    evidence_ref    text,
    amount_gbp      numeric(14, 2) NOT NULL CHECK (amount_gbp > 0),
    basis           text NOT NULL,
    status          varchar(20) NOT NULL DEFAULT 'detected'
                    CHECK (status IN ('detected', 'actioned', 'realised')),
    outcome_note    text,
    recorded_by     text,
    recorded_at     timestamptz NOT NULL DEFAULT now(),
    decided_by      text,
    decided_at      timestamptz,
    raw_metadata    jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS value_risk_lines_company_recorded
    ON plenum_cafm.value_risk_lines (organization_id, recorded_at);
