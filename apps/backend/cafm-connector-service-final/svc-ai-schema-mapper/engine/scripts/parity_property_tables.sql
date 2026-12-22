-- An owner's property records, as the deployed plenum_cafm holds them (schema only, dumped read-only
-- 11 Dec 2026). The parity template is db/01_schema.sql plus migrations, which predate these tables;
-- leases and tenants are there in an older shape, so they are replaced by the deployed one.
DROP TABLE IF EXISTS plenum_cafm.leases CASCADE;
DROP TABLE IF EXISTS plenum_cafm.tenants CASCADE;
-- The deployed energy_meters names a meter's end use in description (HVAC, Lighting, Whole building);
-- db/01_schema.sql does not have the column.
ALTER TABLE plenum_cafm.energy_meters ADD COLUMN IF NOT EXISTS description text;
-- asset_warranties as the 4 Dec 2026 load left it on the deployed database (us-pm-data/06_warranties.sql).
ALTER TABLE plenum_cafm.asset_warranties ADD COLUMN IF NOT EXISTS organization_id uuid,
    ADD COLUMN IF NOT EXISTS building_id uuid, ADD COLUMN IF NOT EXISTS warranty_type varchar(40),
    ADD COLUMN IF NOT EXISTS data_batch text;
--
-- PostgreSQL database dump
--






--
-- Name: acquisition_assessments; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.acquisition_assessments (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    assessment_type character varying(80) NOT NULL,
    subject character varying(40) NOT NULL,
    assessment_date date,
    prepared_by character varying(160),
    finding text NOT NULL,
    condition_rating character varying(20),
    remaining_useful_life_years numeric(5,1),
    recommended_action text,
    cost_estimate numeric(14,2),
    document_id uuid,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    notes text
);


--
-- Name: TABLE acquisition_assessments; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.acquisition_assessments IS 'Reports commissioned before the building was bought: property condition (roof, structure, systems), environmental and land assessments, survey, flood and seismic. remaining_useful_life_years is as at assessment_date. document_id is empty until the report file is uploaded.';


--
-- Name: affordable_inspection_rules; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.affordable_inspection_rules (
    rule_code character varying(40) NOT NULL,
    program character varying(120) NOT NULL,
    authority character varying(160) NOT NULL,
    inspection_cycle text NOT NULL,
    source_url text NOT NULL,
    verified_on date NOT NULL,
    verification_note text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE affordable_inspection_rules; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.affordable_inspection_rules IS 'How often affordable housing programs inspect a property (inspection timelines), by program.';


--
-- Name: affordable_programs; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.affordable_programs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    program character varying(120) NOT NULL,
    agency character varying(160) NOT NULL,
    restricted_units integer,
    compliance_period_end date,
    notes text,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: agency_inspections; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.agency_inspections (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    program_id uuid,
    agency character varying(160),
    inspection_date date,
    score numeric(5,1),
    result character varying(20),
    next_inspection_due date,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    inspection_category character varying(60)
);


--
-- Name: budget_actuals; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.budget_actuals (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    fiscal_year integer NOT NULL,
    period_month date NOT NULL,
    account_code character varying(10) NOT NULL,
    account_name character varying(120) NOT NULL,
    category character varying(30) NOT NULL,
    account_group character varying(60),
    budget_amount numeric(14,2) NOT NULL,
    actual_amount numeric(14,2),
    variance_amount numeric(14,2) GENERATED ALWAYS AS ((actual_amount - budget_amount)) STORED,
    variance_is_favorable boolean GENERATED ALWAYS AS (
CASE
    WHEN ((actual_amount IS NULL) OR (actual_amount = budget_amount)) THEN NULL::boolean
    WHEN ((category)::text = 'income'::text) THEN (actual_amount > budget_amount)
    ELSE (actual_amount < budget_amount)
END) STORED,
    variance_note text,
    actual_source character varying(40),
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    period_months smallint
);


--
-- Name: TABLE budget_actuals; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.budget_actuals IS 'Budget against actual for each building, month and account. actual_amount is empty for a month that is not closed. variance_amount = actual minus budget; variance_is_favorable is true when income is above budget or a cost is below it. actual_source names the records the actual was added up from (work_orders, vendor_contracts, utility_bills, tenant_ledger, timesheets, insurance_policies, property_tax_assessments, loans, capex_projects) or ledger_only when it has no detail records.';


--
-- Name: COLUMN budget_actuals.period_months; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON COLUMN plenum_cafm.budget_actuals.period_months IS 'How many months this row covers from period_month (1 = a month; 3 = a quarter). Null means one month.';


--
-- Name: building_kpi_snapshots; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.building_kpi_snapshots (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    as_of date NOT NULL,
    region character varying(40),
    property_type character varying(60),
    capacity numeric,
    occupied numeric,
    capacity_unit character varying(20),
    compliance_due integer,
    compliant integer,
    violations_opened integer,
    violations_closed integer,
    ytd_noi_budget numeric,
    ytd_noi_actual numeric,
    annual_expense_budget numeric,
    utility_budget numeric,
    data_batch text,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: TABLE building_kpi_snapshots; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.building_kpi_snapshots IS 'A building''s headline figures on one date: capacity and occupancy, compliance items due and compliant, violations opened and closed, NOI budget and actual year to date, annual expense and utility budgets.';


--
-- Name: building_profiles; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.building_profiles (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    building_code character varying(40) NOT NULL,
    city character varying(80) NOT NULL,
    state_code character(2) NOT NULL,
    state_name character varying(60) NOT NULL,
    region character varying(40) NOT NULL,
    market character varying(120),
    property_class character varying(10),
    rentable_area_sqft numeric(12,2) NOT NULL,
    unit_count integer NOT NULL,
    purchase_date date NOT NULL,
    purchase_price numeric(16,2) NOT NULL,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    owning_entity character varying(160) NOT NULL,
    ownership_structure character varying(160),
    asset_manager character varying(120),
    property_manager character varying(120),
    fiscal_year_start_month smallint DEFAULT 1 NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE building_profiles; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.building_profiles IS 'One row per building: where it is (city, state, region), who owns it, when it was bought and for how much, and its rentable area and unit count. Use for comparisons across regions and for ownership questions.';


--
-- Name: building_violations; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.building_violations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    violation_number character varying(60) NOT NULL,
    agency character varying(160) NOT NULL,
    category character varying(40) NOT NULL,
    severity character varying(20) NOT NULL,
    description text NOT NULL,
    issued_date date NOT NULL,
    cure_due_date date,
    status character varying(12) NOT NULL,
    closed_date date,
    penalty_amount numeric(12,2) DEFAULT 0 NOT NULL,
    penalty_paid boolean DEFAULT false NOT NULL,
    asset_id uuid,
    asset_code text,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT building_violations_check CHECK ((((status)::text = 'closed'::text) = (closed_date IS NOT NULL))),
    CONSTRAINT building_violations_severity_check CHECK (((severity)::text = ANY ((ARRAY['hazardous'::character varying, 'major'::character varying, 'minor'::character varying])::text[]))),
    CONSTRAINT building_violations_status_check CHECK (((status)::text = ANY ((ARRAY['open'::character varying, 'closed'::character varying])::text[])))
);


--
-- Name: TABLE building_violations; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.building_violations IS 'Violations issued against a building by a city or state agency: when issued, how serious, open or closed, and the date closed. Closure performance = share closed and days from issued_date to closed_date.';


--
-- Name: capex_project_assets; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.capex_project_assets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    project_id uuid NOT NULL,
    asset_id uuid NOT NULL,
    asset_code text NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE capex_project_assets; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.capex_project_assets IS 'Which assets (asset_id -> assets.id) each capital project replaces or upgrades.';


--
-- Name: capex_projects; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.capex_projects (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    project_code character varying(40) NOT NULL,
    project_name character varying(200) NOT NULL,
    category character varying(40),
    description text,
    status character varying(20),
    schedule_status character varying(20),
    budget_amount numeric(14,2) NOT NULL,
    spent_prior_years numeric(14,2) DEFAULT 0 NOT NULL,
    spent_ytd numeric(14,2) DEFAULT 0 NOT NULL,
    spent_to_date numeric(14,2) GENERATED ALWAYS AS ((spent_prior_years + spent_ytd)) STORED,
    forecast_at_completion numeric(14,2) NOT NULL,
    forecast_variance numeric(14,2) GENERATED ALWAYS AS ((forecast_at_completion - budget_amount)) STORED,
    pct_complete numeric(5,2),
    planned_start date,
    planned_completion date NOT NULL,
    forecast_completion date NOT NULL,
    actual_completion date,
    source_assessment_id uuid,
    notes text,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    expected_annual_noi_benefit numeric,
    CONSTRAINT capex_projects_pct_complete_check CHECK (((pct_complete >= (0)::numeric) AND (pct_complete <= (100)::numeric))),
    CONSTRAINT capex_projects_schedule_status_check CHECK (((schedule_status)::text = ANY ((ARRAY['on track'::character varying, 'behind'::character varying, 'at risk'::character varying, 'complete'::character varying, 'not started'::character varying])::text[]))),
    CONSTRAINT capex_projects_status_check CHECK (((status)::text = ANY ((ARRAY['planned'::character varying, 'in progress'::character varying, 'complete'::character varying, 'on hold'::character varying])::text[])))
);


--
-- Name: TABLE capex_projects; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.capex_projects IS 'Capital projects: budget, spend to date, forecast at completion and schedule. schedule_status says whether a project is on track or behind; forecast_variance = forecast at completion minus budget (positive = over budget). spent_ytd is this fiscal year''s spend.';


--
-- Name: employees; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.employees (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    employee_code character varying(40) NOT NULL,
    full_name character varying(120),
    job_title character varying(80) NOT NULL,
    staff_category character varying(30) NOT NULL,
    pay_type character varying(10),
    hourly_rate numeric(8,2),
    annual_salary numeric(12,2),
    hire_date date,
    termination_date date,
    termination_reason character varying(60),
    employment_status character varying(12) NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT employees_employment_status_check CHECK (((employment_status)::text = ANY ((ARRAY['active'::character varying, 'terminated'::character varying])::text[]))),
    CONSTRAINT employees_pay_type_check CHECK (((pay_type)::text = ANY ((ARRAY['hourly'::character varying, 'salaried'::character varying])::text[]))),
    CONSTRAINT employees_staff_category_check CHECK (((staff_category)::text = ANY ((ARRAY['Engineering'::character varying, 'Janitorial'::character varying, 'Front desk'::character varying, 'Management'::character varying])::text[])))
);


--
-- Name: TABLE employees; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.employees IS 'Building staff on the owner''s payroll (not vendor technicians): one row per employee with role, category, hire date and, if they left, termination date. Headcount = employment_status active. Turnover = terminations in a period against average headcount.';


--
-- Name: energy_supply_contracts; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.energy_supply_contracts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    utility character varying(20) NOT NULL,
    supplier character varying(160) NOT NULL,
    arrangement character varying(40) NOT NULL,
    contract_ref character varying(60),
    start_date date,
    end_date date,
    agreed_escalation_pct_per_year numeric(5,2),
    terms text NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT energy_supply_contracts_arrangement_check CHECK (((arrangement)::text = ANY ((ARRAY['retail supply contract'::character varying, 'regulated utility tariff'::character varying])::text[]))),
    CONSTRAINT energy_supply_contracts_utility_check CHECK (((utility)::text = ANY ((ARRAY['electricity'::character varying, 'gas'::character varying])::text[])))
);


--
-- Name: TABLE energy_supply_contracts; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.energy_supply_contracts IS 'How each building buys electricity and gas: a signed retail supply contract with an agreed yearly price escalation, or the regulated utility tariff (no contract, agreed_escalation_pct_per_year empty). Compare agreed_escalation_pct_per_year with the actual change in energy_tariff_history.';


--
-- Name: energy_tariff_history; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.energy_tariff_history (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    meter_id uuid NOT NULL,
    utility character varying(20) NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    rate_per_kwh numeric(10,6) NOT NULL,
    change_vs_prior_pct numeric(6,2),
    supply_contract_id uuid,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    supplier character varying(160),
    supply_arrangement character varying(40),
    agreed_escalation_pct_per_year numeric(5,2),
    CONSTRAINT energy_tariff_history_utility_check CHECK (((utility)::text = ANY ((ARRAY['electricity'::character varying, 'gas'::character varying])::text[])))
);


--
-- Name: TABLE energy_tariff_history; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.energy_tariff_history IS 'Price per kWh for each building''s main electricity and gas meter (meter_id -> energy_meters.id) over time. The row with effective_to empty is the current price and equals the meter''s tariff. change_vs_prior_pct is the year-on-year change in cost per unit of energy. supplier, supply_arrangement and agreed_escalation_pct_per_year are copied from energy_supply_contracts: compare agreed_escalation_pct_per_year (empty on a regulated tariff) with change_vs_prior_pct to see whether a price rise matches the signed contract.';


--
-- Name: floorplans; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.floorplans (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    floorplan_code character varying(20) NOT NULL,
    interior_area_sqft numeric,
    has_balcony boolean,
    spec_text text,
    source_file character varying(120),
    data_batch text,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: TABLE floorplans; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.floorplans IS 'A unit floorplan type in a building (e.g. A1): interior area, balcony, and its specification text. Units name their floorplan.';


--
-- Name: gl_accounts; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.gl_accounts (
    account_code character varying(10) NOT NULL,
    account_name character varying(120) NOT NULL,
    category character varying(30) NOT NULL,
    account_group character varying(60),
    counts_toward_noi boolean NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT gl_accounts_category_check CHECK (((category)::text = ANY ((ARRAY['income'::character varying, 'operating expense'::character varying, 'debt service'::character varying, 'capital'::character varying])::text[])))
);


--
-- Name: TABLE gl_accounts; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.gl_accounts IS 'Chart of accounts for the property budget. NOI = income accounts minus operating expense accounts (counts_toward_noi). Debt service and capital sit below NOI.';


--
-- Name: inspection_deficiencies; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.inspection_deficiencies (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    inspection_id uuid,
    unit_id uuid,
    category character varying(60) NOT NULL,
    severity character varying(20),
    description text NOT NULL,
    status character varying(12) NOT NULL,
    correction_due date,
    completed_date date,
    work_order_id uuid,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    unit_code character varying(40),
    CONSTRAINT inspection_deficiencies_status_check CHECK (((status)::text = ANY ((ARRAY['outstanding'::character varying, 'completed'::character varying])::text[])))
);


--
-- Name: insurance_claims; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.insurance_claims (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    policy_id uuid,
    claim_number character varying(60) NOT NULL,
    date_of_loss date,
    reported_date date,
    topic character varying(40) NOT NULL,
    description text NOT NULL,
    amount_requested numeric(14,2) NOT NULL,
    amount_received numeric(14,2) DEFAULT 0 NOT NULL,
    status character varying(20) NOT NULL,
    closed_date date,
    asset_id uuid,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT insurance_claims_status_check CHECK (((status)::text = ANY ((ARRAY['open'::character varying, 'paid'::character varying, 'partially paid'::character varying, 'denied'::character varying])::text[])))
);


--
-- Name: TABLE insurance_claims; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.insurance_claims IS 'Past insurance claims on a building: what happened (topic, description), the amount requested and the amount received.';


--
-- Name: insurance_policies; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.insurance_policies (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    policy_number character varying(60) NOT NULL,
    coverage_type character varying(40) NOT NULL,
    insurer character varying(160),
    broker character varying(160),
    coverage_limit numeric(16,2),
    deductible numeric(14,2),
    annual_premium numeric(14,2),
    effective_date date,
    expiration_date date NOT NULL,
    status character varying(12) NOT NULL,
    renewal_status character varying(40),
    notes text,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT insurance_policies_coverage_type_check CHECK (((coverage_type)::text = ANY ((ARRAY['property'::character varying, 'general liability'::character varying, 'umbrella liability'::character varying, 'equipment breakdown'::character varying, 'terrorism'::character varying, 'flood'::character varying, 'earthquake'::character varying, 'windstorm'::character varying, 'business interruption'::character varying, 'environmental liability'::character varying])::text[]))),
    CONSTRAINT insurance_policies_status_check CHECK (((status)::text = ANY ((ARRAY['active'::character varying, 'expired'::character varying])::text[])))
);


--
-- Name: TABLE insurance_policies; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.insurance_policies IS 'Insurance the OWNER holds on the building (property, liability, umbrella, flood and so on). expiration_date is the renewal deadline. Not the contractors'' insurance certificates, which are in compliance_certificates.';


--
-- Name: invoice_payments; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.invoice_payments (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid,
    invoice_verification_id uuid,
    invoice_ref character varying(120) NOT NULL,
    vendor_id uuid,
    vendor_name character varying(255),
    invoice_date date,
    due_date date,
    amount numeric(14,2) NOT NULL,
    payment_status character varying(20) NOT NULL,
    processing_stage character varying(40),
    paid_date date,
    amount_paid numeric(14,2) DEFAULT 0 NOT NULL,
    gl_account_code character varying(10),
    gl_account_name character varying(120),
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT invoice_payments_check CHECK ((((payment_status)::text = 'paid'::text) = (paid_date IS NOT NULL))),
    CONSTRAINT invoice_payments_payment_status_check CHECK (((payment_status)::text = ANY ((ARRAY['paid'::character varying, 'unpaid'::character varying])::text[]))),
    CONSTRAINT invoice_payments_processing_stage_check CHECK (((processing_stage)::text = ANY ((ARRAY['paid'::character varying, 'approved, awaiting payment'::character varying, 'on hold, disputed lines'::character varying, 'overdue'::character varying])::text[])))
);


--
-- Name: TABLE invoice_payments; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.invoice_payments IS 'Accounts payable status of each vendor invoice (invoice_verification_id -> invoice_verifications.id, same invoice as the invoices view): invoice date, due date, paid or unpaid, and the budget account (gl_account_code) it is charged to.';


--
-- Name: leases; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.leases (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    org_id uuid NOT NULL,
    lease_ref character varying(160),
    tenant_id uuid,
    space_id uuid,
    start_date date,
    end_date date,
    rent_amount numeric(16,2),
    currency character varying(8),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    organization_id uuid,
    building_id uuid,
    unit_id uuid,
    lease_type character varying(40),
    status character varying(20),
    area_sqft numeric(12,2),
    base_rent_psf_annual numeric(10,2),
    move_in_date date,
    move_out_date date,
    is_renewal boolean DEFAULT false NOT NULL,
    prior_lease_id uuid,
    prior_rent_amount numeric(14,2),
    renewal_status character varying(30),
    renewal_offer_amount numeric(14,2),
    renewal_offer_date date,
    notice_to_vacate_date date,
    security_deposit numeric(14,2),
    annual_escalation_pct numeric(5,2),
    cam_monthly numeric(14,2),
    tax_monthly numeric(14,2),
    insurance_monthly numeric(14,2),
    percentage_rent_rate numeric(5,2),
    percentage_rent_breakpoint_annual numeric(14,2),
    data_batch text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT leases_renewal_status_chk CHECK (((renewal_status IS NULL) OR ((renewal_status)::text = ANY ((ARRAY['renewed'::character varying, 'not renewed'::character varying, 'not started'::character varying, 'renewal offered'::character varying, 'in negotiation'::character varying, 'notice to vacate'::character varying])::text[])))),
    CONSTRAINT leases_status_chk CHECK (((status IS NULL) OR ((status)::text = ANY ((ARRAY['active'::character varying, 'expired'::character varying, 'future'::character varying])::text[]))))
);


--
-- Name: COLUMN leases.rent_amount; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON COLUMN plenum_cafm.leases.rent_amount IS 'Base rent per MONTH, in the lease currency.';


--
-- Name: COLUMN leases.prior_rent_amount; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON COLUMN plenum_cafm.leases.prior_rent_amount IS 'Monthly base rent of the lease this one replaced on the same unit (renewal or new tenant). Lease trade-out = rent_amount against this.';


--
-- Name: COLUMN leases.renewal_status; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON COLUMN plenum_cafm.leases.renewal_status IS 'Expired lease: renewed / not renewed. Active lease near expiry: not started / renewal offered / in negotiation / notice to vacate.';


--
-- Name: loan_insurance_requirements; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.loan_insurance_requirements (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    loan_id uuid NOT NULL,
    coverage_type character varying(40) NOT NULL,
    minimum_limit numeric(16,2),
    policy_id uuid,
    compliance_status character varying(20) NOT NULL,
    status_as_of date NOT NULL,
    note text,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT loan_insurance_requirements_compliance_status_check CHECK (((compliance_status)::text = ANY ((ARRAY['met'::character varying, 'not active'::character varying, 'below minimum'::character varying])::text[])))
);


--
-- Name: TABLE loan_insurance_requirements; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.loan_insurance_requirements IS 'Insurance cover each loan agreement requires, the policy that answers it, and whether it is met. not active = no in-force policy of that type; below minimum = a policy is in force but its limit is under the required minimum.';


--
-- Name: loans; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.loans (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    loan_number character varying(60) NOT NULL,
    lender character varying(160),
    loan_type character varying(40),
    original_principal numeric(16,2),
    origination_date date,
    maturity_date date,
    interest_rate_pct numeric(6,3) NOT NULL,
    rate_type character varying(12),
    amortization_years integer,
    monthly_payment numeric(14,2) NOT NULL,
    annual_debt_service numeric(14,2) NOT NULL,
    current_balance numeric(16,2) NOT NULL,
    balance_as_of date NOT NULL,
    next_payment_due date NOT NULL,
    next_payment_interest numeric(14,2),
    next_payment_principal numeric(14,2),
    balloon_at_maturity numeric(16,2),
    status character varying(12) DEFAULT 'current'::character varying NOT NULL,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE loans; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.loans IS 'Debt on a building: lender, interest rate, monthly payment (debt service), next due date and remaining balance.';


--
-- Name: local_law_requirements; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.local_law_requirements (
    scheme character varying(40) NOT NULL,
    requirement_name character varying(160) NOT NULL,
    jurisdiction character varying(80) NOT NULL,
    city character varying(80),
    state_code character(2) NOT NULL,
    country_code character(2) DEFAULT 'US'::bpchar NOT NULL,
    authority character varying(160) NOT NULL,
    applies_to text NOT NULL,
    frequency text NOT NULL,
    due_rule text NOT NULL,
    source_url text NOT NULL,
    verified_on date NOT NULL,
    verification_note text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE local_law_requirements; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.local_law_requirements IS 'City and state rules a building must file under (energy benchmarking, emissions, energy audits, facade and gas piping inspections). scheme matches regulatory_filings.scheme, where each building''s own filings and due dates are kept.';


--
-- Name: ownership_transfers; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.ownership_transfers (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    sequence_no integer NOT NULL,
    transfer_date date NOT NULL,
    from_entity character varying(160),
    to_entity character varying(160) NOT NULL,
    transfer_type character varying(60) NOT NULL,
    consideration numeric(16,2),
    is_current_owner boolean DEFAULT false NOT NULL,
    notes text,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE ownership_transfers; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.ownership_transfers IS 'Chain of ownership: each change of owning entity in date order (sequence_no), ending with the current owner.';


--
-- Name: property_tax_assessments; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.property_tax_assessments (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    tax_year integer NOT NULL,
    jurisdiction character varying(120),
    assessed_value numeric(16,2),
    annual_tax numeric(14,2),
    appeal_deadline date,
    deadline_basis text NOT NULL,
    appeal_status character varying(30) NOT NULL,
    appeal_filed_date date,
    assessed_value_after_appeal numeric(16,2),
    tax_savings numeric(14,2),
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    notice_date date,
    CONSTRAINT property_tax_assessments_appeal_status_check CHECK (((appeal_status)::text = ANY ((ARRAY['deadline upcoming'::character varying, 'not filed'::character varying, 'filed, decision pending'::character varying, 'settled'::character varying, 'reduction granted'::character varying])::text[])))
);


--
-- Name: TABLE property_tax_assessments; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.property_tax_assessments IS 'Property tax by building and tax year: assessed value, annual tax, the appeal (protest) deadline with the rule it comes from, and where the appeal stands. appeal_deadline is empty where the authority has not published the date.';


--
-- Name: property_valuations; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.property_valuations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    valuation_date date,
    valuation_type character varying(40),
    appraiser character varying(160),
    market_value numeric(16,2),
    cap_rate_pct numeric(5,2),
    noi_used numeric(16,2),
    value_per_sqft numeric(10,2),
    method character varying(60),
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    notes text
);


--
-- Name: TABLE property_valuations; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.property_valuations IS 'Appraised market value of a building by date, with the cap rate and NOI the appraiser used. The latest valuation_date is the current value on record.';


--
-- Name: staff_monthly_summaries; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.staff_monthly_summaries (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    month date NOT NULL,
    regular_hours numeric,
    overtime_hours numeric,
    beginning_headcount integer,
    ending_headcount integer,
    separations integer,
    technician_average_headcount numeric,
    technician_separations integer,
    data_batch text,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: TABLE staff_monthly_summaries; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.staff_monthly_summaries IS 'A building''s staff per month: regular and overtime hours, headcount at the start and end, separations (staff who left), and technician headcount and separations - for turnover and overtime trends.';


--
-- Name: staff_overtime_snapshots; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.staff_overtime_snapshots (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    as_of date NOT NULL,
    ot_week numeric,
    ot_dec_mtd numeric,
    ot_q4_to_date numeric,
    ot_ytd numeric,
    data_batch text,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: TABLE staff_overtime_snapshots; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.staff_overtime_snapshots IS 'Overtime hours per employee on one date: this week, December month to date, Q4 to date and year to date.';


--
-- Name: staff_shifts; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.staff_shifts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    shift_date date NOT NULL,
    start_time time without time zone NOT NULL,
    end_time time without time zone NOT NULL,
    shift_type character varying(20),
    scheduled_hours numeric(5,2) NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE staff_shifts; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.staff_shifts IS 'Staff rota: who is scheduled on which date and hours. Filter shift_date to a week for that week''s schedule; staff_category on employees separates maintenance (Engineering) from the rest.';


--
-- Name: subsidy_receivables; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.subsidy_receivables (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    program_id uuid,
    agency character varying(160),
    period_month date NOT NULL,
    amount_billed numeric(14,2) NOT NULL,
    amount_received numeric(14,2) DEFAULT 0 NOT NULL,
    balance numeric(14,2) GENERATED ALWAYS AS ((amount_billed - amount_received)) STORED,
    received_date date,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    potential_rental_income numeric,
    earned_rental_income numeric
);


--
-- Name: tenant_ledger; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.tenant_ledger (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    lease_id uuid,
    tenant_id uuid,
    unit_id uuid NOT NULL,
    charge_ref character varying(80) NOT NULL,
    charge_type character varying(30) NOT NULL,
    period_month date,
    due_date date,
    amount numeric(14,2) NOT NULL,
    amount_paid numeric(14,2) DEFAULT 0 NOT NULL,
    balance numeric(14,2) GENERATED ALWAYS AS ((amount - amount_paid)) STORED,
    paid_date date,
    status character varying(12) NOT NULL,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT tenant_ledger_amount_check CHECK ((amount > (0)::numeric)),
    CONSTRAINT tenant_ledger_amount_paid_check CHECK ((amount_paid >= (0)::numeric)),
    CONSTRAINT tenant_ledger_charge_type_check CHECK (((charge_type)::text = ANY (ARRAY['base rent'::text, 'CAM'::text, 'real estate tax'::text, 'insurance'::text, 'percentage rent'::text, 'other'::text]))),
    CONSTRAINT tenant_ledger_check CHECK ((amount_paid <= amount)),
    CONSTRAINT tenant_ledger_status_check CHECK (((status)::text = ANY ((ARRAY['paid'::character varying, 'partial'::character varying, 'unpaid'::character varying])::text[])))
);


--
-- Name: TABLE tenant_ledger; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.tenant_ledger IS 'What each tenant was billed and what they paid: one row per lease, month and charge type (base rent, CAM, real estate tax, insurance, percentage rent). balance is what is still owed. Delinquency = balance > 0 on rows whose due_date has passed.';


--
-- Name: tenant_recertifications; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.tenant_recertifications (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    unit_id uuid,
    lease_id uuid,
    program_id uuid,
    due_date date NOT NULL,
    status character varying(12) NOT NULL,
    completed_date date,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    unit_code character varying(40),
    CONSTRAINT tenant_recertifications_status_check CHECK (((status)::text = ANY ((ARRAY['pending'::character varying, 'complete'::character varying])::text[])))
);


--
-- Name: tenants; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.tenants (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    org_id uuid NOT NULL,
    tenant_code character varying(120),
    tenant_name character varying(255),
    contact_email character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    organization_id uuid,
    building_id uuid,
    tenant_type character varying(20),
    industry character varying(80),
    contact_name character varying(120),
    contact_phone character varying(40),
    data_batch text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: timesheets; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.timesheets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    week_start date NOT NULL,
    week_ending date NOT NULL,
    regular_hours numeric(6,2),
    overtime_hours numeric(6,2) DEFAULT 0 NOT NULL,
    hourly_rate numeric(8,2),
    regular_pay numeric(12,2),
    overtime_pay numeric(12,2) DEFAULT 0 NOT NULL,
    currency character(3) DEFAULT 'USD'::bpchar NOT NULL,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE timesheets; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.timesheets IS 'Hours worked per hourly employee per week (Monday to Sunday), split into regular and overtime hours with the pay for each. Overtime is paid at 1.5 times hourly_rate. Salaried staff have no timesheets.';


--
-- Name: units; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.units (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    section_id uuid,
    unit_code character varying(40) NOT NULL,
    unit_name character varying(80) NOT NULL,
    floor_label character varying(60),
    unit_type character varying(20) NOT NULL,
    bedrooms smallint,
    bathrooms numeric(3,1),
    has_balcony boolean,
    is_affordable boolean,
    area_sqft numeric(12,2) NOT NULL,
    status character varying(20) NOT NULL,
    market_rent_monthly numeric(14,2),
    market_rent_psf_annual numeric(10,2),
    floorplan_document_id uuid,
    notes text,
    data_batch text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    floorplan_id uuid,
    CONSTRAINT units_area_sqft_check CHECK ((area_sqft > (0)::numeric)),
    CONSTRAINT units_status_check CHECK (((status)::text = ANY ((ARRAY['occupied'::character varying, 'vacant'::character varying, 'down'::character varying])::text[]))),
    CONSTRAINT units_unit_type_check CHECK (((unit_type)::text = ANY ((ARRAY['office'::character varying, 'retail'::character varying, 'storage'::character varying, 'residential'::character varying])::text[])))
);


--
-- Name: TABLE units; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.units IS 'Lettable units: office suites, retail units, apartments. One row per unit with its floor (section_id -> building_sections), area, status (occupied / vacant / down) and market rent. Occupancy and vacancy rates come from status and area_sqft. bedrooms, bathrooms, has_balcony and is_affordable apply to residential units only. floorplan_document_id is empty until a floorplan file is uploaded.';


--
-- Name: usage_expectations; Type: TABLE; Schema: plenum_cafm; Owner: -
--

CREATE TABLE plenum_cafm.usage_expectations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    building_id uuid NOT NULL,
    meter_id uuid,
    asset_id uuid,
    period_month date,
    expected_kwh numeric,
    actual_kwh numeric,
    contract_rate_per_kwh numeric,
    data_batch text,
    created_at timestamp with time zone DEFAULT now(),
    CONSTRAINT usage_expectations_check CHECK (((meter_id IS NOT NULL) OR (asset_id IS NOT NULL)))
);


--
-- Name: TABLE usage_expectations; Type: COMMENT; Schema: plenum_cafm; Owner: -
--

COMMENT ON TABLE plenum_cafm.usage_expectations IS 'Expected against actual electricity use (kWh) for a meter in a month, or for a piece of equipment; the gap is over- or under-consumption.';


--
-- Name: acquisition_assessments acquisition_assessments_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.acquisition_assessments
    ADD CONSTRAINT acquisition_assessments_pkey PRIMARY KEY (id);


--
-- Name: affordable_inspection_rules affordable_inspection_rules_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.affordable_inspection_rules
    ADD CONSTRAINT affordable_inspection_rules_pkey PRIMARY KEY (rule_code);


--
-- Name: affordable_programs affordable_programs_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.affordable_programs
    ADD CONSTRAINT affordable_programs_pkey PRIMARY KEY (id);


--
-- Name: agency_inspections agency_inspections_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.agency_inspections
    ADD CONSTRAINT agency_inspections_pkey PRIMARY KEY (id);


--
-- Name: budget_actuals budget_actuals_building_id_period_month_account_code_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.budget_actuals
    ADD CONSTRAINT budget_actuals_building_id_period_month_account_code_key UNIQUE (building_id, period_month, account_code);


--
-- Name: budget_actuals budget_actuals_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.budget_actuals
    ADD CONSTRAINT budget_actuals_pkey PRIMARY KEY (id);


--
-- Name: building_kpi_snapshots building_kpi_snapshots_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.building_kpi_snapshots
    ADD CONSTRAINT building_kpi_snapshots_pkey PRIMARY KEY (id);


--
-- Name: building_profiles building_profiles_building_id_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.building_profiles
    ADD CONSTRAINT building_profiles_building_id_key UNIQUE (building_id);


--
-- Name: building_profiles building_profiles_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.building_profiles
    ADD CONSTRAINT building_profiles_pkey PRIMARY KEY (id);


--
-- Name: building_violations building_violations_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.building_violations
    ADD CONSTRAINT building_violations_pkey PRIMARY KEY (id);


--
-- Name: building_violations building_violations_violation_number_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.building_violations
    ADD CONSTRAINT building_violations_violation_number_key UNIQUE (violation_number);


--
-- Name: capex_project_assets capex_project_assets_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.capex_project_assets
    ADD CONSTRAINT capex_project_assets_pkey PRIMARY KEY (id);


--
-- Name: capex_project_assets capex_project_assets_project_id_asset_id_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.capex_project_assets
    ADD CONSTRAINT capex_project_assets_project_id_asset_id_key UNIQUE (project_id, asset_id);


--
-- Name: capex_projects capex_projects_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.capex_projects
    ADD CONSTRAINT capex_projects_pkey PRIMARY KEY (id);


--
-- Name: capex_projects capex_projects_project_code_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.capex_projects
    ADD CONSTRAINT capex_projects_project_code_key UNIQUE (project_code);


--
-- Name: employees employees_employee_code_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.employees
    ADD CONSTRAINT employees_employee_code_key UNIQUE (employee_code);


--
-- Name: employees employees_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.employees
    ADD CONSTRAINT employees_pkey PRIMARY KEY (id);


--
-- Name: energy_supply_contracts energy_supply_contracts_building_id_utility_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.energy_supply_contracts
    ADD CONSTRAINT energy_supply_contracts_building_id_utility_key UNIQUE (building_id, utility);


--
-- Name: energy_supply_contracts energy_supply_contracts_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.energy_supply_contracts
    ADD CONSTRAINT energy_supply_contracts_pkey PRIMARY KEY (id);


--
-- Name: energy_tariff_history energy_tariff_history_meter_id_effective_from_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.energy_tariff_history
    ADD CONSTRAINT energy_tariff_history_meter_id_effective_from_key UNIQUE (meter_id, effective_from);


--
-- Name: energy_tariff_history energy_tariff_history_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.energy_tariff_history
    ADD CONSTRAINT energy_tariff_history_pkey PRIMARY KEY (id);


--
-- Name: floorplans floorplans_building_id_floorplan_code_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.floorplans
    ADD CONSTRAINT floorplans_building_id_floorplan_code_key UNIQUE (building_id, floorplan_code);


--
-- Name: floorplans floorplans_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.floorplans
    ADD CONSTRAINT floorplans_pkey PRIMARY KEY (id);


--
-- Name: gl_accounts gl_accounts_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.gl_accounts
    ADD CONSTRAINT gl_accounts_pkey PRIMARY KEY (account_code);


--
-- Name: inspection_deficiencies inspection_deficiencies_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.inspection_deficiencies
    ADD CONSTRAINT inspection_deficiencies_pkey PRIMARY KEY (id);


--
-- Name: insurance_claims insurance_claims_claim_number_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.insurance_claims
    ADD CONSTRAINT insurance_claims_claim_number_key UNIQUE (claim_number);


--
-- Name: insurance_claims insurance_claims_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.insurance_claims
    ADD CONSTRAINT insurance_claims_pkey PRIMARY KEY (id);


--
-- Name: insurance_policies insurance_policies_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.insurance_policies
    ADD CONSTRAINT insurance_policies_pkey PRIMARY KEY (id);


--
-- Name: insurance_policies insurance_policies_policy_number_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.insurance_policies
    ADD CONSTRAINT insurance_policies_policy_number_key UNIQUE (policy_number);


--
-- Name: invoice_payments invoice_payments_invoice_verification_id_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.invoice_payments
    ADD CONSTRAINT invoice_payments_invoice_verification_id_key UNIQUE (invoice_verification_id);


--
-- Name: invoice_payments invoice_payments_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.invoice_payments
    ADD CONSTRAINT invoice_payments_pkey PRIMARY KEY (id);


--
-- Name: leases leases_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.leases
    ADD CONSTRAINT leases_pkey PRIMARY KEY (id);


--
-- Name: loan_insurance_requirements loan_insurance_requirements_loan_id_coverage_type_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.loan_insurance_requirements
    ADD CONSTRAINT loan_insurance_requirements_loan_id_coverage_type_key UNIQUE (loan_id, coverage_type);


--
-- Name: loan_insurance_requirements loan_insurance_requirements_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.loan_insurance_requirements
    ADD CONSTRAINT loan_insurance_requirements_pkey PRIMARY KEY (id);


--
-- Name: loans loans_loan_number_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.loans
    ADD CONSTRAINT loans_loan_number_key UNIQUE (loan_number);


--
-- Name: loans loans_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.loans
    ADD CONSTRAINT loans_pkey PRIMARY KEY (id);


--
-- Name: local_law_requirements local_law_requirements_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.local_law_requirements
    ADD CONSTRAINT local_law_requirements_pkey PRIMARY KEY (scheme);


--
-- Name: ownership_transfers ownership_transfers_building_id_sequence_no_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.ownership_transfers
    ADD CONSTRAINT ownership_transfers_building_id_sequence_no_key UNIQUE (building_id, sequence_no);


--
-- Name: ownership_transfers ownership_transfers_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.ownership_transfers
    ADD CONSTRAINT ownership_transfers_pkey PRIMARY KEY (id);


--
-- Name: property_tax_assessments property_tax_assessments_building_id_tax_year_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.property_tax_assessments
    ADD CONSTRAINT property_tax_assessments_building_id_tax_year_key UNIQUE (building_id, tax_year);


--
-- Name: property_tax_assessments property_tax_assessments_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.property_tax_assessments
    ADD CONSTRAINT property_tax_assessments_pkey PRIMARY KEY (id);


--
-- Name: property_valuations property_valuations_building_id_valuation_date_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.property_valuations
    ADD CONSTRAINT property_valuations_building_id_valuation_date_key UNIQUE (building_id, valuation_date);


--
-- Name: property_valuations property_valuations_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.property_valuations
    ADD CONSTRAINT property_valuations_pkey PRIMARY KEY (id);


--
-- Name: staff_monthly_summaries staff_monthly_summaries_building_id_month_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.staff_monthly_summaries
    ADD CONSTRAINT staff_monthly_summaries_building_id_month_key UNIQUE (building_id, month);


--
-- Name: staff_monthly_summaries staff_monthly_summaries_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.staff_monthly_summaries
    ADD CONSTRAINT staff_monthly_summaries_pkey PRIMARY KEY (id);


--
-- Name: staff_overtime_snapshots staff_overtime_snapshots_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.staff_overtime_snapshots
    ADD CONSTRAINT staff_overtime_snapshots_pkey PRIMARY KEY (id);


--
-- Name: staff_shifts staff_shifts_employee_id_shift_date_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.staff_shifts
    ADD CONSTRAINT staff_shifts_employee_id_shift_date_key UNIQUE (employee_id, shift_date);


--
-- Name: staff_shifts staff_shifts_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.staff_shifts
    ADD CONSTRAINT staff_shifts_pkey PRIMARY KEY (id);


--
-- Name: subsidy_receivables subsidy_receivables_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.subsidy_receivables
    ADD CONSTRAINT subsidy_receivables_pkey PRIMARY KEY (id);


--
-- Name: tenant_ledger tenant_ledger_charge_ref_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_ledger
    ADD CONSTRAINT tenant_ledger_charge_ref_key UNIQUE (charge_ref);


--
-- Name: tenant_ledger tenant_ledger_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_ledger
    ADD CONSTRAINT tenant_ledger_pkey PRIMARY KEY (id);


--
-- Name: tenant_recertifications tenant_recertifications_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_recertifications
    ADD CONSTRAINT tenant_recertifications_pkey PRIMARY KEY (id);


--
-- Name: tenants tenants_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenants
    ADD CONSTRAINT tenants_pkey PRIMARY KEY (id);


--
-- Name: timesheets timesheets_employee_id_week_start_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.timesheets
    ADD CONSTRAINT timesheets_employee_id_week_start_key UNIQUE (employee_id, week_start);


--
-- Name: timesheets timesheets_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.timesheets
    ADD CONSTRAINT timesheets_pkey PRIMARY KEY (id);


--
-- Name: units units_building_id_unit_code_key; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.units
    ADD CONSTRAINT units_building_id_unit_code_key UNIQUE (building_id, unit_code);


--
-- Name: units units_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.units
    ADD CONSTRAINT units_pkey PRIMARY KEY (id);


--
-- Name: usage_expectations usage_expectations_pkey; Type: CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.usage_expectations
    ADD CONSTRAINT usage_expectations_pkey PRIMARY KEY (id);


--
-- Name: acquisition_assessments_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX acquisition_assessments_org_building_idx ON plenum_cafm.acquisition_assessments USING btree (organization_id, building_id);


--
-- Name: affordable_programs_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX affordable_programs_org_building_idx ON plenum_cafm.affordable_programs USING btree (organization_id, building_id);


--
-- Name: agency_inspections_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX agency_inspections_org_building_idx ON plenum_cafm.agency_inspections USING btree (organization_id, building_id);


--
-- Name: budget_actuals_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX budget_actuals_org_building_idx ON plenum_cafm.budget_actuals USING btree (organization_id, building_id, period_month);


--
-- Name: building_violations_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX building_violations_org_building_idx ON plenum_cafm.building_violations USING btree (organization_id, building_id);


--
-- Name: capex_project_assets_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX capex_project_assets_org_building_idx ON plenum_cafm.capex_project_assets USING btree (organization_id, building_id);


--
-- Name: capex_projects_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX capex_projects_org_building_idx ON plenum_cafm.capex_projects USING btree (organization_id, building_id);


--
-- Name: employees_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX employees_org_building_idx ON plenum_cafm.employees USING btree (organization_id, building_id);


--
-- Name: energy_supply_contracts_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX energy_supply_contracts_org_building_idx ON plenum_cafm.energy_supply_contracts USING btree (organization_id, building_id);


--
-- Name: energy_tariff_history_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX energy_tariff_history_org_building_idx ON plenum_cafm.energy_tariff_history USING btree (organization_id, building_id);


--
-- Name: inspection_deficiencies_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX inspection_deficiencies_org_building_idx ON plenum_cafm.inspection_deficiencies USING btree (organization_id, building_id);


--
-- Name: insurance_claims_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX insurance_claims_org_building_idx ON plenum_cafm.insurance_claims USING btree (organization_id, building_id);


--
-- Name: insurance_policies_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX insurance_policies_org_building_idx ON plenum_cafm.insurance_policies USING btree (organization_id, building_id);


--
-- Name: invoice_payments_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX invoice_payments_org_building_idx ON plenum_cafm.invoice_payments USING btree (organization_id, building_id);


--
-- Name: leases_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX leases_org_building_idx ON plenum_cafm.leases USING btree (organization_id, building_id);


--
-- Name: leases_unit_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX leases_unit_idx ON plenum_cafm.leases USING btree (unit_id);


--
-- Name: loan_insurance_requirements_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX loan_insurance_requirements_org_building_idx ON plenum_cafm.loan_insurance_requirements USING btree (organization_id, building_id);


--
-- Name: loans_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX loans_org_building_idx ON plenum_cafm.loans USING btree (organization_id, building_id);


--
-- Name: ownership_transfers_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX ownership_transfers_org_building_idx ON plenum_cafm.ownership_transfers USING btree (organization_id, building_id);


--
-- Name: property_tax_assessments_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX property_tax_assessments_org_building_idx ON plenum_cafm.property_tax_assessments USING btree (organization_id, building_id);


--
-- Name: property_valuations_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX property_valuations_org_building_idx ON plenum_cafm.property_valuations USING btree (organization_id, building_id);


--
-- Name: staff_shifts_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX staff_shifts_org_building_idx ON plenum_cafm.staff_shifts USING btree (organization_id, building_id, shift_date);


--
-- Name: subsidy_receivables_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX subsidy_receivables_org_building_idx ON plenum_cafm.subsidy_receivables USING btree (organization_id, building_id);


--
-- Name: tenant_ledger_lease_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX tenant_ledger_lease_idx ON plenum_cafm.tenant_ledger USING btree (lease_id);


--
-- Name: tenant_ledger_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX tenant_ledger_org_building_idx ON plenum_cafm.tenant_ledger USING btree (organization_id, building_id, period_month);


--
-- Name: tenant_recertifications_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX tenant_recertifications_org_building_idx ON plenum_cafm.tenant_recertifications USING btree (organization_id, building_id);


--
-- Name: timesheets_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX timesheets_org_building_idx ON plenum_cafm.timesheets USING btree (organization_id, building_id, week_ending);


--
-- Name: units_org_building_idx; Type: INDEX; Schema: plenum_cafm; Owner: -
--

CREATE INDEX units_org_building_idx ON plenum_cafm.units USING btree (organization_id, building_id);


--
-- Name: agency_inspections agency_inspections_program_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.agency_inspections
    ADD CONSTRAINT agency_inspections_program_id_fkey FOREIGN KEY (program_id) REFERENCES plenum_cafm.affordable_programs(id);


--
-- Name: budget_actuals budget_actuals_account_code_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.budget_actuals
    ADD CONSTRAINT budget_actuals_account_code_fkey FOREIGN KEY (account_code) REFERENCES plenum_cafm.gl_accounts(account_code);


--
-- Name: capex_project_assets capex_project_assets_project_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.capex_project_assets
    ADD CONSTRAINT capex_project_assets_project_id_fkey FOREIGN KEY (project_id) REFERENCES plenum_cafm.capex_projects(id);


--
-- Name: capex_projects capex_projects_source_assessment_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.capex_projects
    ADD CONSTRAINT capex_projects_source_assessment_id_fkey FOREIGN KEY (source_assessment_id) REFERENCES plenum_cafm.acquisition_assessments(id);


--
-- Name: energy_tariff_history energy_tariff_history_supply_contract_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.energy_tariff_history
    ADD CONSTRAINT energy_tariff_history_supply_contract_id_fkey FOREIGN KEY (supply_contract_id) REFERENCES plenum_cafm.energy_supply_contracts(id);


--
-- Name: leases fk_leases_tenant; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.leases
    ADD CONSTRAINT fk_leases_tenant FOREIGN KEY (tenant_id) REFERENCES plenum_cafm.tenants(id) ON DELETE SET NULL;


--
-- Name: inspection_deficiencies inspection_deficiencies_inspection_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.inspection_deficiencies
    ADD CONSTRAINT inspection_deficiencies_inspection_id_fkey FOREIGN KEY (inspection_id) REFERENCES plenum_cafm.agency_inspections(id);


--
-- Name: inspection_deficiencies inspection_deficiencies_unit_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.inspection_deficiencies
    ADD CONSTRAINT inspection_deficiencies_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES plenum_cafm.units(id);


--
-- Name: insurance_claims insurance_claims_policy_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.insurance_claims
    ADD CONSTRAINT insurance_claims_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES plenum_cafm.insurance_policies(id);


--
-- Name: invoice_payments invoice_payments_gl_account_code_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.invoice_payments
    ADD CONSTRAINT invoice_payments_gl_account_code_fkey FOREIGN KEY (gl_account_code) REFERENCES plenum_cafm.gl_accounts(account_code);


--
-- Name: leases leases_prior_lease_fk; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.leases
    ADD CONSTRAINT leases_prior_lease_fk FOREIGN KEY (prior_lease_id) REFERENCES plenum_cafm.leases(id);


--
-- Name: leases leases_unit_fk; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.leases
    ADD CONSTRAINT leases_unit_fk FOREIGN KEY (unit_id) REFERENCES plenum_cafm.units(id);


--
-- Name: loan_insurance_requirements loan_insurance_requirements_loan_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.loan_insurance_requirements
    ADD CONSTRAINT loan_insurance_requirements_loan_id_fkey FOREIGN KEY (loan_id) REFERENCES plenum_cafm.loans(id);


--
-- Name: loan_insurance_requirements loan_insurance_requirements_policy_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.loan_insurance_requirements
    ADD CONSTRAINT loan_insurance_requirements_policy_id_fkey FOREIGN KEY (policy_id) REFERENCES plenum_cafm.insurance_policies(id);


--
-- Name: staff_overtime_snapshots staff_overtime_snapshots_employee_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.staff_overtime_snapshots
    ADD CONSTRAINT staff_overtime_snapshots_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES plenum_cafm.employees(id);


--
-- Name: staff_shifts staff_shifts_employee_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.staff_shifts
    ADD CONSTRAINT staff_shifts_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES plenum_cafm.employees(id);


--
-- Name: subsidy_receivables subsidy_receivables_program_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.subsidy_receivables
    ADD CONSTRAINT subsidy_receivables_program_id_fkey FOREIGN KEY (program_id) REFERENCES plenum_cafm.affordable_programs(id);


--
-- Name: tenant_ledger tenant_ledger_lease_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_ledger
    ADD CONSTRAINT tenant_ledger_lease_id_fkey FOREIGN KEY (lease_id) REFERENCES plenum_cafm.leases(id);


--
-- Name: tenant_ledger tenant_ledger_tenant_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_ledger
    ADD CONSTRAINT tenant_ledger_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES plenum_cafm.tenants(id);


--
-- Name: tenant_ledger tenant_ledger_unit_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_ledger
    ADD CONSTRAINT tenant_ledger_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES plenum_cafm.units(id);


--
-- Name: tenant_recertifications tenant_recertifications_lease_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_recertifications
    ADD CONSTRAINT tenant_recertifications_lease_id_fkey FOREIGN KEY (lease_id) REFERENCES plenum_cafm.leases(id);


--
-- Name: tenant_recertifications tenant_recertifications_program_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_recertifications
    ADD CONSTRAINT tenant_recertifications_program_id_fkey FOREIGN KEY (program_id) REFERENCES plenum_cafm.affordable_programs(id);


--
-- Name: tenant_recertifications tenant_recertifications_unit_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.tenant_recertifications
    ADD CONSTRAINT tenant_recertifications_unit_id_fkey FOREIGN KEY (unit_id) REFERENCES plenum_cafm.units(id);


--
-- Name: timesheets timesheets_employee_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.timesheets
    ADD CONSTRAINT timesheets_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES plenum_cafm.employees(id);


--
-- Name: units units_floorplan_id_fkey; Type: FK CONSTRAINT; Schema: plenum_cafm; Owner: -
--

ALTER TABLE ONLY plenum_cafm.units
    ADD CONSTRAINT units_floorplan_id_fkey FOREIGN KEY (floorplan_id) REFERENCES plenum_cafm.floorplans(id);


--
-- PostgreSQL database dump complete
--


