-- Public records for a building (engines/public_records/, 4 Dec 2026): New York City and Washington DC.
--
-- building_public_ids holds the identifiers a public register knows a building by: for New York
-- City the tax lot (BBL) and the building number (BIN); for Washington DC the square-suffix-lot (SSL),
-- kept in parcel_id. Found from the address by the city's own address register or entered by hand.
-- building_public_records keeps the latest read of each register (violations, facade filings,
-- energy benchmarking and performance, permits, property records, assessment) for a building:
-- one row per source, replaced on every refresh, with a summary the chat reads and the records it
-- was built from.
CREATE TABLE IF NOT EXISTS plenum_cafm.building_public_ids (
    building_id     uuid PRIMARY KEY,
    organization_id uuid,
    jurisdiction    text NOT NULL DEFAULT 'nyc',
    parcel_id       text,
    bbl             text,
    bin             text,
    address         text,
    borough         text,
    latitude        double precision,
    longitude       double precision,
    matched_from    text,
    matched_label   text,
    updated_by      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS plenum_cafm.building_public_records (
    building_id     uuid NOT NULL,
    source          text NOT NULL,
    organization_id uuid,
    ok              boolean NOT NULL DEFAULT true,
    error           text,
    summary         jsonb NOT NULL DEFAULT '{}'::jsonb,
    records         jsonb NOT NULL DEFAULT '[]'::jsonb,
    fetched_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (building_id, source)
);
CREATE INDEX IF NOT EXISTS building_public_records_org ON plenum_cafm.building_public_records (organization_id);
