-- The number a vendor or building has on an official register, and what the register said (25 Dec 2026).
--
-- A vendor: its Companies House number, its waste carrier registration. A building: its NHS
-- organisation code, its food hygiene rating ID. One number per register for each of them.
--
-- text, not numeric: vendors.company_registration_number is numeric on one database, and a
-- UK company number can start with a zero or two letters (00445790, SC123456).
--
-- Bounded to a company. Additive and idempotent.
CREATE TABLE IF NOT EXISTS plenum_cafm.official_register_numbers (
    id              uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    subject_kind    varchar(10) NOT NULL CHECK (subject_kind IN ('vendor', 'building')),
    subject_id      uuid NOT NULL,
    register        varchar(30) NOT NULL,
    number          varchar(20) NOT NULL,
    status          varchar(20),
    message         text,
    evidence        jsonb NOT NULL DEFAULT '{}'::jsonb,
    checked_at      timestamptz,
    updated_by      text,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT official_register_numbers_one_each
        UNIQUE (organization_id, subject_kind, subject_id, register)
);
