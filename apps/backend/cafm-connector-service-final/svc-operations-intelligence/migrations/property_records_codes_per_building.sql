-- An owner's property records: codes unique within their building, not across every company
-- (11 Dec 2026).
--
-- These registers were created with codes unique across the whole table: one employee "S1", one loan
-- "L-001", one charge "C-1" for every company and every building on the platform. An upload for a
-- second building with its own employee S1 had that row dropped as a duplicate - silently - and its
-- rota then had no employee to link to. Each code is now unique within its building, which is what
-- the records mean and what the migration's own duplicate check (write_node._NATURAL_KEYS) keys on.
--
-- And a budget line or a vendor payment had to name a GL code already in gl_accounts, a list shared
-- by every company: a company's own chart of accounts was refused row by row. Both registers carry
-- the account's name and category themselves, so the two links are dropped.
--
-- Only ever loosens: a constraint is replaced by a weaker one, so no existing row can fail it.
-- Idempotent, and a no-op where the tables do not exist.

DO $$
DECLARE
    spec  text[];
    specs text[][] := ARRAY[
        ARRAY['employees',          'employees_employee_code_key',              'employee_code'],
        ARRAY['capex_projects',     'capex_projects_project_code_key',          'project_code'],
        ARRAY['loans',              'loans_loan_number_key',                    'loan_number'],
        ARRAY['insurance_policies', 'insurance_policies_policy_number_key',     'policy_number'],
        ARRAY['insurance_claims',   'insurance_claims_claim_number_key',        'claim_number'],
        ARRAY['tenant_ledger',      'tenant_ledger_charge_ref_key',             'charge_ref'],
        ARRAY['building_violations','building_violations_violation_number_key', 'violation_number']
    ];
    per_building text;
BEGIN
    FOREACH spec SLICE 1 IN ARRAY specs LOOP
        CONTINUE WHEN to_regclass('plenum_cafm.' || spec[1]) IS NULL;
        per_building := spec[1] || '_building_id_' || spec[3] || '_key';
        IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
                        JOIN pg_namespace n ON n.oid = t.relnamespace
                       WHERE n.nspname = 'plenum_cafm' AND t.relname = spec[1] AND c.conname = per_building) THEN
            EXECUTE format('ALTER TABLE plenum_cafm.%I ADD CONSTRAINT %I UNIQUE (building_id, %I)',
                           spec[1], per_building, spec[3]);
        END IF;
        EXECUTE format('ALTER TABLE plenum_cafm.%I DROP CONSTRAINT IF EXISTS %I', spec[1], spec[2]);
    END LOOP;

    IF to_regclass('plenum_cafm.budget_actuals') IS NOT NULL THEN
        ALTER TABLE plenum_cafm.budget_actuals DROP CONSTRAINT IF EXISTS budget_actuals_account_code_fkey;
    END IF;
    IF to_regclass('plenum_cafm.invoice_payments') IS NOT NULL THEN
        ALTER TABLE plenum_cafm.invoice_payments DROP CONSTRAINT IF EXISTS invoice_payments_gl_account_code_fkey;
    END IF;
EXCEPTION WHEN insufficient_privilege THEN
    -- A service connecting as a role that does not own these tables must still start: ops-intel refuses
    -- to start on a failed migration. Nothing is changed (the block is undone) and the reason is logged.
    RAISE WARNING 'property_records_codes_per_building: not applied (%), run it as the tables'' owner', SQLERRM;
END $$;
