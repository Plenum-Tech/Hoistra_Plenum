-- What one person has put away from their decision queue, for good (25 Dec 2026).
--
-- A snooze hides an item in one browser for a day. An archive is the person's own on every
-- device, and lasts until they bring the item back. The item itself is not touched: it stays
-- pending, and stays in everybody else's queue.
--
-- item_key names the THING, not the row about it (the frontend's queueLive.archiveKey): the
-- engines raise the same certificate or meter again on a schedule, and an archive that named a
-- row would come undone overnight.
--
-- priority is the item's own when it was put away. If the item later becomes more urgent than
-- that - a certificate archived at P3 that has since lapsed and is P1 - it is shown again.
--
-- Bounded to a company and a person: both are required. Additive and idempotent.
CREATE TABLE IF NOT EXISTS plenum_cafm.queue_archives (
    id              uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    user_id         uuid NOT NULL,
    item_key        text NOT NULL,
    priority        varchar(2) NOT NULL CHECK (priority IN ('P1', 'P2', 'P3', 'P4')),
    archived_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT queue_archives_one_per_person UNIQUE (organization_id, user_id, item_key)
);
