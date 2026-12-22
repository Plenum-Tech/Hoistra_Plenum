-- Two more kinds of cover an owner's policy can be: business interruption and environmental
-- liability.
--
-- insurance_policies allowed eight cover types (property, general liability, umbrella
-- liability, equipment breakdown, terrorism, flood, earthquake, windstorm), written for a US
-- portfolio. An Australian portfolio's policy register also holds business interruption and
-- environmental liability, and a policy of either kind was refused by the table: sixteen of
-- forty policies in the first Australian portfolio could not be loaded.
--
-- The list is widened, not removed: a cover type nobody has named is still refused, so a typo
-- does not become a ninth kind of insurance. Guarded so it does nothing where the table does
-- not exist or the list is already the wide one; the swap is one statement, so the table is
-- never left without the check.
DO $cover$
BEGIN
    IF to_regclass('plenum_cafm.insurance_policies') IS NULL THEN
        RETURN;
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_constraint c
        WHERE c.conrelid = 'plenum_cafm.insurance_policies'::regclass
          AND c.conname = 'insurance_policies_coverage_type_check'
          AND pg_get_constraintdef(c.oid) LIKE '%business interruption%'
          AND pg_get_constraintdef(c.oid) LIKE '%environmental liability%'
    ) THEN
        RETURN;
    END IF;
    ALTER TABLE plenum_cafm.insurance_policies
        DROP CONSTRAINT IF EXISTS insurance_policies_coverage_type_check,
        ADD CONSTRAINT insurance_policies_coverage_type_check CHECK (
            coverage_type IN (
                'property', 'general liability', 'umbrella liability', 'equipment breakdown',
                'terrorism', 'flood', 'earthquake', 'windstorm',
                'business interruption', 'environmental liability'
            )
        );
END
$cover$;
