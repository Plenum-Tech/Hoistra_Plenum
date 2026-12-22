-- Which certificate types a particular building has to hold.
--
-- Coverage counted every Building type in a country's pack as required of every building in
-- that country, because nothing recorded otherwise. That is tolerable while a pack holds only
-- what nearly every commercial building has. It stops being true the moment the pack holds
-- conditional types: a medical gas commissioning test, a radiation licence, a cooling tower
-- registration that exists in one state. Required of every building, those would show an office
-- tower as missing a steriliser validation.
--
-- Two additions, both additive and idempotent. This file's name sorts after
-- phase2_compliance_engine.sql, which creates the pack table.
--
-- 1. A pack type says whether it is expected of every building (the default, and what every
--    type was until now) or only of a building whose own record says so.
ALTER TABLE plenum_cafm.country_certificate_packs
    ADD COLUMN IF NOT EXISTS applies_by_default boolean NOT NULL DEFAULT true;

-- 2. A building's own record, one line per certificate type: it applies here, or it does not,
--    and why. "Does not apply" removes a default type from what the building is measured
--    against; "applies" adds a conditional one. No line means the pack's default stands.
--    Bounded to a company and a building like every other table: both are required.
CREATE TABLE IF NOT EXISTS plenum_cafm.building_certificate_applicability (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id       uuid NOT NULL,
    building_id           uuid NOT NULL,
    country_code          varchar(8) NOT NULL,
    certificate_type_code varchar(80) NOT NULL,
    applies               boolean NOT NULL,
    reason                text,
    owner                 text,
    action                text,
    source_ref            text,
    recorded_by           text,
    recorded_at           timestamptz NOT NULL DEFAULT now(),
    raw_metadata          jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT building_certificate_applicability_one_line_per_type
        UNIQUE (building_id, certificate_type_code)
);

CREATE INDEX IF NOT EXISTS building_certificate_applicability_company
    ON plenum_cafm.building_certificate_applicability (organization_id, building_id);
