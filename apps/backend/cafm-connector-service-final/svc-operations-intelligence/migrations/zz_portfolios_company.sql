-- Portfolios belong to a company, and a building names its portfolio (15 Dec 2026).
--
-- ⚠ Applies to the SHARED production database on the next deploy (migrations run at startup).
--   Bala's approval is needed before this file is pushed.
--
-- plenum_cafm.portfolios (udr_building_graph.sql) had no company column, so a portfolio could not
-- be held to one company: its name would show to any. Both columns are additive and nullable; no
-- row is rewritten. Until both exist, the portfolio routes list nothing (engines/portfolios.py
-- checks for them), so there is nothing to leak in between.
--
-- A building names its portfolio itself. sites.portfolio_id stays as the graph drew it but is not
-- read: no portfolio has ever existed to link a site to, and a per-building link lets one site's
-- buildings sit in different portfolios.
--
-- Named to sort after udr_building_graph.sql, which creates the portfolios table.

ALTER TABLE plenum_cafm.portfolios ADD COLUMN IF NOT EXISTS organization_id UUID;
CREATE INDEX IF NOT EXISTS ix_portfolios_org ON plenum_cafm.portfolios (organization_id);

ALTER TABLE plenum_cafm.buildings ADD COLUMN IF NOT EXISTS portfolio_id UUID;
CREATE INDEX IF NOT EXISTS ix_buildings_portfolio ON plenum_cafm.buildings (portfolio_id);
