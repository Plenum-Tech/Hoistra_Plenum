"""Per-building / per-vendor CountryPack coverage %."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.logging import get_logger
from ...shared.vendor_identity import live_vendor_sql
from . import certificates as cert_svc
from .country_pack import list_pack_types
from .verification_sources import normalize_country

log = get_logger(__name__)


def _in_country(rows: list[dict[str, Any]], country: str) -> tuple[list[dict[str, Any]], int]:
    """Split certificates into those belonging to ``country`` and a count of the rest.

    Coverage is scored against ONE country's pack, so it may only count that country's
    certificates. Without this both coverage endpoints scored the whole register against
    whichever pack was asked for: a UK request measured a Dubai hospital's DCD fire
    certificate against the UK's 27 types, found none of them, and reported the building
    at 0% — then labelled it United Kingdom, because the row echoed the REQUESTED country
    rather than the building's own. One portfolio of UK buildings hid it; the first
    non-UK building made it visible.

    A certificate with no country recorded is counted in neither. It cannot be scored
    against a pack it never named, and defaulting it to UK is how a Dubai certificate
    ends up in a British coverage figure. The count is returned so the caller can say
    they exist rather than silently dropping them.
    """
    keep: list[dict[str, Any]] = []
    unscoped = 0
    for r in rows:
        raw = str(r.get("country_code") or "").strip()
        if not raw:
            unscoped += 1
        elif normalize_country(raw) == country:
            keep.append(r)
    return keep, unscoped


# What the `required` denominator counts. Today there is exactly one basis: every Building
# type in the country pack. No data anywhere records which types a PARTICULAR building is
# obliged to hold (building_country_packs stores only a version, and pack types carry no
# applicability), so coverage is "how many of the pack's types this building has on record"
# — not a compliance score. A building with one certificate reads 3.7% against the 27-type
# UK pack even when the other 26 types could never apply to it. Callers must say which
# basis they are showing; the field exists per row as well as per response so a row stays
# self-describing once a per-site basis is added.
REQUIRED_BASIS_COUNTRY_PACK = "country_pack"
# The per-site basis (22 Dec 2026). A building that has lines in
# building_certificate_applicability is measured against what those lines say: a pack type
# recorded as not applying is taken out, and a conditional type (applies_by_default false:
# a medical gas test, a radiation licence) is added only where a line says it applies or the
# building already holds one. A building with no lines is measured exactly as before.
REQUIRED_BASIS_BUILDING_RECORD = "country_pack_and_building_record"
REQUIRED_BASIS_NOTE = (
    "`required` starts from the Building types the country pack expects of every building. "
    "Where a building has its own applicability record (required_basis "
    "country_pack_and_building_record), types recorded as not applying are removed and "
    "conditional types recorded as applying are added. Where it has none, this measures pack "
    "completeness, not compliance — no building is expected to hold every type."
)


def _as_uuid_str(value: Any) -> str | None:
    """The key as a UUID string, or None when the sites table keys on a varchar."""
    if not value:
        return None
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError):
        return None


def _one_building_name(rows: list[dict[str, Any]]) -> str | None:
    """The building's name, when every certificate in the bucket names the same one.

    A bucket keyed on a site reference that matches no row in ``plenum_cafm.sites`` had only
    the reference to show: a building appeared in coverage as "B-761" while its certificates
    called it "Banksia Quay Tower". The screen joins the two by name, so the same building was
    listed twice, once with coverage and no certificates and once the other way round. The
    certificates already say what the building is called.
    """
    names = {str(r.get("building_name") or "").strip() for r in rows} - {""}
    return next(iter(names)) if len(names) == 1 else None


def _pct(on_record: int, required: int) -> float:
    if required <= 0:
        return 100.0
    return round(100.0 * on_record / required, 1)


async def _applicability(
    session: AsyncSession,
    *,
    building_ids: list[str],
    country: str,
    organization_id: UUID | None,
) -> dict[str, dict[str, bool]]:
    """What each building's own record says: ``{building_id: {type_code: applies}}``.

    Read by building id, and by company when one is given, so a line recorded by one company
    never changes another's figure. A database without the table (it arrives with
    phase2_compliance_pack_applicability.sql) answers nothing, and coverage is then the pack
    alone, as it was before the table existed.
    """
    ids = sorted({b for b in (_as_uuid_str(x) for x in building_ids) if b})
    if not ids:
        return {}
    sql = (
        "SELECT building_id::text AS building_id, certificate_type_code, applies "
        "FROM plenum_cafm.building_certificate_applicability "
        "WHERE building_id = ANY(CAST(:ids AS uuid[])) AND upper(country_code) = :country"
    )
    params: dict[str, Any] = {"ids": ids, "country": country.upper()}
    if organization_id:
        sql += " AND organization_id = :oid"
        params["oid"] = str(organization_id)
    try:
        async with session.begin_nested():
            rows = (await session.execute(text(sql), params)).mappings().all()
    except Exception as exc:  # noqa: BLE001 — a missing record must never fail coverage
        log.warning("coverage.applicability_failed", error=str(exc)[:200])
        return {}
    out: dict[str, dict[str, bool]] = {}
    for r in rows:
        out.setdefault(str(r["building_id"]), {})[str(r["certificate_type_code"])] = bool(
            r["applies"]
        )
    return out


def required_of(
    *,
    default_types: set[str],
    conditional_types: set[str],
    held: set[str],
    records: list[dict[str, bool]],
) -> tuple[set[str], set[str]]:
    """The types a building is measured against, and those recorded as not applying.

    ``records`` is one ``{type_code: applies}`` map per building in the bucket (a bucket is
    one building almost always; a site can hold several). A default type is taken out only
    when every one of those buildings records that it does not apply, so one building's
    exemption never hides another's gap. A conditional type is added when any of them
    records that it applies, or when one is already held: a certificate on file is itself
    the statement that the type applies here. A recorded "does not apply" wins over a held
    certificate, because a person wrote it.
    """
    if not records:
        return set(default_types) | (conditional_types & held), set()
    known = default_types | conditional_types
    not_applicable = {
        code for code in known if all(rec.get(code) is False for rec in records)
    }
    applies = {code for code in known if any(rec.get(code) is True for rec in records)}
    required = (default_types - not_applicable) | (
        conditional_types & ((applies | held) - not_applicable)
    )
    return required, not_applicable


async def _site_labels(session: AsyncSession, site_keys: list[str]) -> dict[str, str]:
    """Display names for the site keys certificates actually carry.

    Delegates to ``site_links.site_labels``, which names only columns the live table has.
    The query this replaced selected a ``code`` column ``plenum_cafm.sites`` does not have
    and matched on ``id`` alone, so it raised on every call, was swallowed by the except,
    and returned no labels at all — each per-site row was titled with a raw key.
    """
    from .site_links import site_labels

    return await site_labels(session, site_keys)


async def _site_regions(
    session: AsyncSession, site_keys: list[str]
) -> dict[str, dict[str, str | None]]:
    """Where each site is, for the scope filter's region tier.

    The console narrows country -> region -> building, but coverage rows carried no place
    at all, so every building fell back to "<country> - region not recorded" and the middle
    tier had exactly one entry per country: present, and useless. plenum_cafm.sites has
    held state and city all along.

    Columns are checked against information_schema rather than assumed: this table's shape
    varies by deployment, and naming a column it does not have would raise inside a
    dashboard load.
    """
    keys = [str(k).strip() for k in site_keys if str(k or "").strip()]
    if not keys:
        return {}
    try:
        async with session.begin_nested():
            cols = {
                str(r[0])
                for r in (
                    await session.execute(
                        text(
                            """
                            SELECT column_name FROM information_schema.columns
                            WHERE table_schema = 'plenum_cafm' AND table_name = 'sites'
                            """
                        )
                    )
                ).all()
            }
            key_cols = [c for c in ("site_id", "id", "site_code") if c in cols]
            want = [c for c in ("state", "region", "city") if c in cols]
            if not key_cols or not want:
                return {}
            select = ", ".join([f"{c}::text AS key_{c}" for c in key_cols]
                               + [f"{c}::text AS {c}" for c in want])
            conds = " OR ".join(f"{c}::text = ANY(:ids)" for c in key_cols)
            rows = (
                await session.execute(
                    text(f"SELECT {select} FROM plenum_cafm.sites WHERE {conds}"),
                    {"ids": keys},
                )
            ).mappings().all()
    except Exception as exc:  # noqa: BLE001 — a missing place must never fail coverage
        log.warning("coverage.site_regions_failed", error=str(exc)[:200])
        return {}

    wanted = set(keys)
    out: dict[str, dict[str, str | None]] = {}
    for r in rows:
        place = {c: (r.get(c) or None) for c in ("state", "region", "city")}
        for c in key_cols:
            k = str(r.get(f"key_{c}") or "").strip()
            if k and k in wanted:
                out[k] = place
    return out


async def _vendor_rows(session: AsyncSession, organization_id: UUID | None) -> list[dict[str, Any]]:
    """Vendors coverage can say something about: those holding a certificate, or blocked.

    This used to take the first 500 vendors by name and let the caller filter afterwards
    for "vendors with certificates on file". With 2,073 vendors on the register the cut
    landed in the C's, so a vendor whose name sorted later was dropped before that filter
    ever saw it — 6 of the 13 vendors that actually hold a certificate were missing from
    coverage entirely, and a newly registered one could never appear.

    Selecting on the condition itself is both correct and cheaper: the set that qualifies
    is small, and the limit now bounds a list that is already the right one rather than
    truncating the register alphabetically.

    A retired vendor is never one of them (Hussain, 12 Oct 2026), blocked or not: it keeps its
    certificates as history, and coverage is about vendors who can still be engaged.
    """
    sql = f"""
        SELECT v.id::text AS id, v.vendor_name, v.vendor_code,
               coalesce(v.block_state, 'Clear') AS block_state,
               v.blocked_accreditation_type, v.block_reason
        FROM plenum_cafm.vendors v
        WHERE (
            EXISTS (
                SELECT 1 FROM plenum_cafm.compliance_certificates c
                WHERE c.cert_scope = 'Vendor'
                  AND c.vendor_id IS NOT NULL
                  AND c.vendor_id::text = v.id::text
            )
            OR lower(coalesce(v.block_state, '')) = 'blocked'
        )
          AND {live_vendor_sql('v')}
    """
    params: dict[str, Any] = {}
    if organization_id:
        sql += " AND v.organization_id = :oid"
        params["oid"] = str(organization_id)
    sql += " ORDER BY v.vendor_name NULLS LAST LIMIT 500"
    try:
        async with session.begin_nested():
            rows = (await session.execute(text(sql), params)).mappings().all()
        return [dict(r) for r in rows]
    except Exception:  # noqa: BLE001
        return []


async def building_coverage(
    session: AsyncSession,
    *,
    organization_id: UUID | None = None,
    country_code: str = "UK",
    building_ids: tuple[UUID, ...] | None = None,
) -> dict[str, Any]:
    """Coverage % per building against the Building CountryPack.

    Grouped by the building the certificate belongs to — the linked site when there is one,
    and otherwise the building the document names. Only certificates that name no building
    at all fall into a portfolio bucket.

    This used to key solely on ``site_id``, a UUID column that no certificate could populate
    (``plenum_cafm.sites`` keys on ``site_id VARCHAR(50)`` here), so every building
    certificate in the register landed in one "Portfolio (no site linked)" row: a single
    coverage figure spanning unrelated buildings, gaps that belonged to no building in
    particular, and a dashboard whose per-building rings never found a coverage row to join.
    A building that is not registered as a site is still a building with obligations, so it
    gets its own bucket and its coverage is reported next to the linked ones, marked
    ``linked: false`` so the two are never confused.
    """
    from .site_links import coverage_bucket

    country = normalize_country(country_code)
    pack = await list_pack_types(session, country_code=country, scope="Building")
    # Expected of every building, and expected only where a building's own record says so.
    # A pack row with no such column (a test double, an older row) is a default type.
    default_types = {
        str(p.certificate_type_code)
        for p in pack
        if getattr(p, "certificate_type_code", None) and getattr(p, "applies_by_default", True)
    }
    conditional_types = {
        str(p.certificate_type_code)
        for p in pack
        if getattr(p, "certificate_type_code", None)
        and not getattr(p, "applies_by_default", True)
    }
    pack_known = bool(default_types or conditional_types)

    # Sites with an activated pack — they belong in coverage at 0% even with no certificate
    # on file, because a pack activated on a site is an obligation the site has.
    #
    # building_country_packs carries its own organization_id (activating a pack is a
    # per-company action), so it is filtered the same way the certs below are — without
    # this, every company's activated packs surfaced as placeholder rows in every other
    # company's "buildings in scope", each showing a real site name at 0% coverage.
    #
    # KNOWN GAP: these rows are still not narrowed for a building-restricted caller within
    # their own org. This table keys on plenum_cafm.sites.site_id (VARCHAR), and
    # scope.allows_building() checks against plenum_cafm.buildings.building_id (UUID) — the
    # two are not the same identifier space here, and there is no site_id -> building_id
    # join in this function to bridge them safely. In practice this only surfaces an empty
    # "0% coverage, no certificates on file" placeholder row for an unallocated building
    # that has a pack activated but nothing filed against it yet — no certificate detail
    # leaks through it, unlike the certs filtered above. Close this once that join is
    # available.
    try:
        async with session.begin_nested():
            pack_query = (
                "SELECT site_id::text AS site_id, pack_version, country_code "
                "FROM plenum_cafm.building_country_packs"
            )
            pack_params: dict[str, Any] = {}
            if organization_id:
                pack_query += " WHERE organization_id = :oid"
                pack_params["oid"] = str(organization_id)
            pack_sites = (
                await session.execute(text(pack_query), pack_params)
            ).mappings().all()
        # A site whose activated pack is another country's is another country's
        # obligation. It belongs in that country's coverage, not this one's.
        pack_by_site = {
            str(r["site_id"]): dict(r)
            for r in pack_sites
            if normalize_country(r["country_code"]) == country
        }
    except Exception:  # noqa: BLE001
        pack_by_site = {}

    certs, unscoped = _in_country(
        await cert_svc.list_certificates(
            session,
            cert_scope="Building",
            organization_id=organization_id,
            limit=1000,
            building_ids=building_ids,
        ),
        country,
    )

    buckets: dict[str, dict[str, Any]] = {}

    def _bucket(key: str, *, label: str, linked: bool, site_key: str | None) -> dict[str, Any]:
        b = buckets.get(key)
        if b is None:
            b = {
                "label": label,
                "linked": linked,
                "site_key": site_key,
                "rows": [],
            }
            buckets[key] = b
        elif label and not b["label"]:
            b["label"] = label
        return b

    for site_key in pack_by_site:
        _bucket(f"site:{site_key}", label="", linked=True, site_key=site_key)

    for c in certs:
        key, label, linked = coverage_bucket(c)
        site_key = key.split(":", 1)[1] if linked else None
        b = _bucket(
            key,
            label=label or str(c.get("site_label") or ""),
            linked=linked,
            site_key=site_key,
        )
        b["rows"].append(c)

    _keys = [str(b["site_key"]) for b in buckets.values() if b["site_key"]]
    labels = await _site_labels(session, _keys)
    places = await _site_regions(session, _keys)
    recorded = await _applicability(
        session,
        building_ids=[str(c.get("building_id") or "") for c in certs],
        country=country,
        organization_id=organization_id,
    )

    buildings: list[dict[str, Any]] = []
    for key, b in buckets.items():
        rows = b["rows"]
        site_key = b["site_key"]
        held = {
            str(r.get("certificate_type_code") or r.get("cert_type") or "").strip()
            for r in rows
            if (r.get("certificate_type_code") or r.get("cert_type"))
        }
        bucket_buildings = sorted(
            {str(r.get("building_id")) for r in rows if r.get("building_id")}
        )
        # Every building in the bucket must have a record for the record to be the basis:
        # one building's lines say nothing about its neighbour on the same site.
        records = [recorded[bid] for bid in bucket_buildings if bid in recorded]
        if len(records) != len(bucket_buildings):
            records = []
        required_set, not_applicable = required_of(
            default_types=default_types,
            conditional_types=conditional_types,
            held=held,
            records=records,
        )
        present = held & required_set if pack_known else held
        gaps = sorted(required_set - present) if pack_known else []
        on_record = len(present)
        current = sum(1 for r in rows if str(r.get("status") or "").lower() == "current")
        lapsed = sum(1 for r in rows if str(r.get("status") or "").lower() == "lapsed")
        site_uuid = _as_uuid_str(site_key)
        pack_row = pack_by_site.get(str(site_key)) if site_key else None
        buildings.append(
            {
                # site_id stays the UUID-shaped key the API has always returned; site_ref
                # carries a varchar site key, and both are None for an unlinked building.
                "site_id": site_uuid,
                "site_ref": None if site_uuid else site_key,
                "site_name": (
                    (labels.get(str(site_key)) if site_key else None)
                    or b["label"]
                    or _one_building_name(rows)
                    or (str(site_key) if site_key else "Portfolio (no building on certificate)")
                ),
                # Whether this building is a row in plenum_cafm.sites or only a name on a
                # document. Per-site reporting means something different for each.
                "linked": bool(b["linked"]),
                # Where it is. None for a building that is only a name on a document —
                # the console then says "region not recorded", which is true of that
                # building rather than true of every building.
                "state": (places.get(str(site_key)) or {}).get("state") if site_key else None,
                "region": (places.get(str(site_key)) or {}).get("region") if site_key else None,
                "city": (places.get(str(site_key)) or {}).get("city") if site_key else None,
                "pack_version": (pack_row or {}).get("pack_version"),
                # The building's own country, from the certificates in this bucket — every
                # one of which is in scope, so they agree. Falls back to the activated
                # pack's country, and only then to the request. It used to be the request
                # alone, which is what made a Dubai building read "United Kingdom".
                "country_code": (
                    next(
                        (
                            normalize_country(r.get("country_code"))
                            for r in rows
                            if r.get("country_code")
                        ),
                        None,
                    )
                    or (pack_row or {}).get("country_code")
                    or country
                ),
                "required": len(required_set),
                "required_basis": (
                    REQUIRED_BASIS_BUILDING_RECORD if records else REQUIRED_BASIS_COUNTRY_PACK
                ),
                "on_record": on_record,
                "gaps": gaps,
                # Pack types this building's own record says do not apply to it. They are
                # in neither `required` nor `gaps`; listed so the figure can be explained.
                "not_applicable": sorted(not_applicable),
                "coverage_pct": _pct(on_record, len(required_set)),
                "certificates_total": len(rows),
                "compliant": current,
                "non_compliant": lapsed,
            }
        )

    buildings.sort(
        key=lambda b: (
            b["site_name"] == "Portfolio (no building on certificate)",
            -b["certificates_total"],
            b["site_name"] or "",
        )
    )

    avg = (
        round(sum(b["coverage_pct"] for b in buildings) / len(buildings), 1)
        if buildings
        else 0.0
    )
    return {
        "ok": True,
        "scope": "Building",
        "country_code": country,
        # Building certificates in the register that name no country. Not counted above:
        # a certificate that never said which country's rules it answers to cannot be
        # scored against any country's pack.
        "certificates_without_country": unscoped,
        # The types the pack expects of every building. Conditional types are counted per
        # building, in each row's `required`, only where they apply.
        "required_types": len(default_types),
        "conditional_types": len(conditional_types),
        "required_basis": REQUIRED_BASIS_COUNTRY_PACK,
        "required_basis_note": REQUIRED_BASIS_NOTE,
        "average_coverage_pct": avg,
        "buildings_with_own_record": sum(
            1 for b in buildings if b["required_basis"] == REQUIRED_BASIS_BUILDING_RECORD
        ),
        "buildings_linked_to_site": sum(1 for b in buildings if b["linked"]),
        "buildings_unlinked": sum(1 for b in buildings if not b["linked"]),
        "buildings": buildings,
    }


async def vendor_coverage(
    session: AsyncSession,
    *,
    organization_id: UUID | None = None,
    country_code: str = "UK",
    trade_category: str | None = None,
    building_ids: tuple[UUID, ...] | None = None,
) -> dict[str, Any]:
    """Coverage % per vendor against Vendor CountryPack types (optionally by trade).

    For a restricted caller the vendors are those with a footprint on their buildings."""
    country = normalize_country(country_code)
    pack = await list_pack_types(session, country_code=country, scope="Vendor")
    if trade_category:
        trade_l = trade_category.strip().lower()
        pack = [
            p
            for p in pack
            if str(getattr(p, "trade_category", "") or "").strip().lower() == trade_l
        ]
    required_codes = [
        str(p.certificate_type_code)
        for p in pack
        if getattr(p, "certificate_type_code", None)
        and getattr(p, "applies_by_default", True)
    ]
    # Full vendor pack is large (27 types) — for coverage without trade filter,
    # score against types the vendor actually holds ∪ high-signal core types.
    required_set = set(required_codes)

    vendors = await _vendor_rows(session, organization_id)
    if building_ids is not None:
        from ..auth.access import VENDORS_ON_BUILDINGS_SQL

        if not building_ids:
            vendors = []
        else:
            allowed = (
                await session.execute(
                    text("SELECT v.vendor_id::text FROM "
                         + VENDORS_ON_BUILDINGS_SQL.format(key="scope_building_ids") + " v"),
                    {"scope_building_ids": [str(b) for b in building_ids]},
                )
            ).scalars().all()
            keep = {str(a) for a in allowed}
            vendors = [v for v in vendors if str(v["id"]) in keep]
    # Same rule as buildings: an accreditation is scored against the pack of the country
    # it was issued under. A firm's Dubai DCD approval is not a gap in the UK pack, and
    # scoring it as one blocks a vendor for failing a test it was never sitting.
    certs, unscoped = _in_country(
        await cert_svc.list_certificates(
            session,
            cert_scope="Vendor",
            organization_id=organization_id,
            limit=1000,
        ),
        country,
    )
    by_vendor: dict[str, list[dict[str, Any]]] = {}
    for c in certs:
        vid = str(c.get("vendor_id") or "").strip()
        if not vid:
            # Try metadata name bucket later
            continue
        by_vendor.setdefault(vid, []).append(c)

    out: list[dict[str, Any]] = []
    for v in vendors:
        vid = str(v["id"])
        rows = by_vendor.get(vid, [])
        present = {
            str(r.get("certificate_type_code") or r.get("cert_type") or "").strip()
            for r in rows
            if (r.get("certificate_type_code") or r.get("cert_type"))
        }
        # Without trade filter: coverage = held current-ish types / held+typical insurance cores
        if trade_category:
            denom = required_set
            on_record = len(present & denom)
            gaps = sorted(denom - present)
            required_n = len(denom)
        else:
            # Trade-agnostic: % of vendor's own accreditations that are Current (currency),
            # plus gap count vs pack types they partially cover is less meaningful —
            # report held vs pack intersection and currency.
            relevant = present & required_set if required_set else present
            on_record = len(relevant)
            # Gaps = pack types in same trades as certificates they hold
            trades_held = {
                str(r.get("trade_category") or "").strip().lower()
                for r in rows
                if r.get("trade_category")
            }
            trade_required = {
                str(p.certificate_type_code)
                for p in pack
                if str(getattr(p, "trade_category", "") or "").strip().lower() in trades_held
                # A conditional type (ISO 45001, professional indemnity) is no gap; one the
                # vendor holds counts.
                and (getattr(p, "applies_by_default", True) or str(p.certificate_type_code) in present)
            } if trades_held else set()
            gaps = sorted(trade_required - present) if trade_required else []
            required_n = len(trade_required) if trade_required else max(on_record, 1)
            if trade_required:
                on_record = len(present & trade_required)
            else:
                required_n = max(len(present), 1)
                on_record = len(present)

        current = sum(1 for r in rows if str(r.get("status") or "").lower() == "current")
        lapsed = sum(1 for r in rows if str(r.get("status") or "").lower() == "lapsed")
        out.append(
            {
                "vendor_id": vid,
                "vendor_name": v.get("vendor_name") or v.get("vendor_code") or vid,
                "block_state": v.get("block_state") or "Clear",
                "blocked_accreditation_type": v.get("blocked_accreditation_type"),
                "required": required_n,
                "on_record": on_record,
                "gaps": gaps[:30],
                "coverage_pct": _pct(on_record, required_n),
                "certificates_total": len(rows),
                "compliant": current,
                "non_compliant": lapsed,
                "cleared": str(v.get("block_state") or "Clear").lower() != "blocked"
                and lapsed == 0
                and on_record > 0,
            }
        )

    # Prefer vendors with certificates on file; still include blocked empties
    out = [r for r in out if r["certificates_total"] > 0 or str(r["block_state"]).lower() == "blocked"]
    out.sort(key=lambda r: (-r["certificates_total"], r["coverage_pct"], r["vendor_name"] or ""))
    avg = round(sum(r["coverage_pct"] for r in out) / len(out), 1) if out else 0.0
    return {
        "ok": True,
        "scope": "Vendor",
        "country_code": country,
        "certificates_without_country": unscoped,
        "trade_category": trade_category,
        "average_coverage_pct": avg,
        "vendors": out,
    }
