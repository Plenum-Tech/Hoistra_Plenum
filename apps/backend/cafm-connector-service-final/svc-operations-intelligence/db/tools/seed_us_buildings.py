"""Seed two US test buildings into an EXISTING company - the Empire State Building (New York) and
1001 Pennsylvania Avenue (Washington DC) - with everything the pages read: the asset register with
condition grades and readings, a year of work orders, planned maintenance visits and inspection reports,
four US vendors with contracts and certificates, building certificates against the US pack (current,
expiring and lapsed on purpose), main and sub-meters with twelve months of half-hourly readings, and a
few open anomalies and decision-queue items (4 Dec 2026).

The buildings are real places so their PUBLIC records (engines/public_records/) can be read against
them: size, year and energy use intensity follow the city's own registers (NYC PLUTO and Local Law 84;
DC benchmarking). Everything else - assets, work orders, vendors, certificates, meter readings - is
SYNTHETIC test data, marked so in every row (raw_metadata.synthetic, notes, source). No users and no
organisation are created; nothing that already exists is read for its content or changed.

Built on seed_new_company.py's Seeder (inserts only columns the target database has, ON CONFLICT DO
NOTHING, uuid5 ids), so a second run writes nothing new. Contract SLA terms are written as DRAFTS: a
contract is confirmed by a named person on the Vendors page, never by a seed. Dry run unless --apply:

    python db/tools/seed_us_buildings.py --db hoistra_test
    python db/tools/seed_us_buildings.py --db hoistra_test --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

import asyncpg

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from seed_new_company import Seeder as _Base, dsn_for, h, hf  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")

NS = uuid.UUID("3b8f0e52-9d4c-5a71-8e26-4c1d7a9b0f15")
SEED = "seed:us-public-records"
TODAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
ORG_ID = uuid.UUID("ad88d1ed-4376-447c-8196-e4e5b81d5af6")  # Plenum Technologies
ORG_NAME = "Plenum Technologies"
KBTU_FT2_TO_KWH_M2 = 3.1546

BUILDINGS = [
    {"code": "US-001", "name": "Empire State Building", "address": "350 Fifth Avenue, New York, NY 10118",
     "address_line": "350 Fifth Avenue", "city": "New York", "state": "NY", "postcode": "10118", "tz": "America/New_York",
     "lat": 40.748441, "lon": -73.985656, "floors": 102, "gfa_sqft": 2812739.0, "year_built": 1931,
     "site_eui_kbtu": 59.9, "elec_share": 0.60, "hoist": 72, "tariff_elec": 0.22, "tariff_heat": 0.045,
     "benchmark": "ENERGY STAR / NYC Local Law 84", "region": "New York, NY", "heat_label": "District steam"},
    {"code": "US-002", "name": "1001 Pennsylvania Avenue", "address": "1001 Pennsylvania Avenue NW, Washington, DC 20004",
     "address_line": "1001 Pennsylvania Avenue NW", "city": "Washington", "state": "DC", "postcode": "20004",
     "tz": "America/New_York", "lat": 38.89504695, "lon": -77.02650516, "floors": 13, "gfa_sqft": 876744.0,
     "year_built": 1986, "site_eui_kbtu": 47.5, "elec_share": 0.78, "hoist": 68, "tariff_elec": 0.15, "tariff_heat": 0.04,
     "benchmark": "ENERGY STAR / DC BEPS", "region": "Washington, DC", "heat_label": "Natural gas"},
]
for b in BUILDINGS:
    b["id"] = uuid.uuid5(NS, f"building:{b['code']}")
    b["location_id"] = uuid.uuid5(NS, f"location:{b['code']}")
    b["gia_m2"] = round(b["gfa_sqft"] / 10.7639, 1)
    b["eui"] = round(b["site_eui_kbtu"] * KBTU_FT2_TO_KWH_M2, 1)
    b["elec_eui"] = round(b["eui"] * b["elec_share"], 1)
    b["heat_eui"] = round(b["eui"] * (1 - b["elec_share"]), 1)

# (type code, name, manufacturer, model, criticality, design life, replacement USD, vendor code, trade, category)
ASSETS = [
    ("AHU-01", "Air handling unit 1 - low-rise floors", "Trane", "Performance Climate Changer", "high", 20, 240000, "USMECH", "Mechanical", "HVAC · Air Handling"),
    ("AHU-02", "Air handling unit 2 - high-rise floors", "Trane", "Performance Climate Changer", "high", 20, 240000, "USMECH", "Mechanical", "HVAC · Air Handling"),
    ("CHILLER-01", "Centrifugal chiller 1", "Carrier", "19XR", "high", 23, 680000, "USMECH", "Mechanical", "HVAC · Chillers"),
    ("TOWER-01", "Cooling tower 1 - roof", "BAC", "Series 3000", "high", 20, 310000, "USMECH", "Mechanical", "HVAC · Heat Rejection"),
    ("BOILER-01", "Heating boiler / steam converter 1", "Cleaver-Brooks", "CBEX Elite", "high", 25, 195000, "USMECH", "Mechanical", "HVAC · Heating"),
    ("PUMP-01", "Chilled water pump 1", "Bell & Gossett", "e-1510", "medium", 20, 28000, "USMECH", "Mechanical", "HVAC · Pumps"),
    ("ELEV-01", "Passenger elevator bank A - car 1", "Otis", "Gen2 Premier", "high", 25, 420000, "USELEV", "Lifts", "Vertical Transport"),
    ("ELEV-02", "Passenger elevator bank A - car 2", "Otis", "Gen2 Premier", "high", 25, 420000, "USELEV", "Lifts", "Vertical Transport"),
    ("FIRE-PANEL-01", "Fire alarm control panel - main", "Notifier", "NFS2-3030", "high", 15, 65000, "USFIRE", "Fire", "Fire · Detection"),
    ("FIRE-PUMP-01", "Fire pump - sprinkler system", "Aurora", "Series 480", "high", 25, 120000, "USFIRE", "Fire", "Fire · Suppression"),
    ("GEN-01", "Emergency generator", "Caterpillar", "C32 1000 kW", "high", 25, 450000, "USELEC", "Electrical", "Electrical · Standby Power"),
    ("SWGR-01", "Main switchgear", "Eaton", "Magnum DS", "high", 30, 380000, "USELEC", "Electrical", "Electrical · Distribution"),
    ("BACKFLOW-01", "Backflow preventer - domestic water", "Watts", "LF909", "medium", 15, 9500, "USMECH", "Plumbing", "Plumbing · Water"),
]

VENDORS = [
    ("USMECH", "Hudson Mechanical Services", "Mechanical", "New York", "US_EPA_608", 1120),
    ("USELEV", "Liberty Elevator Co.", "Lifts", "New York", "US_STATE_CONTRACTOR_LICENSE", 1360),
    ("USFIRE", "Patriot Fire Protection", "Fire", "Washington", "US_NICET_FIRE", 1040),
    ("USELEC", "Capitol Electrical Contractors", "Electrical", "Washington", "US_STATE_CONTRACTOR_LICENSE", 1080),
]
#: Days from today to each vendor's accreditation and insurance expiry - Patriot's insurance has lapsed.
VENDOR_CERT_DAYS = {"USMECH": (402, 188), "USELEV": (233, 61), "USFIRE": (151, -9), "USELEC": (288, 24)}

# US pack building certificates: (type, months, issuer, result)
BUILDING_CERTS = [
    ("US_FIRE_ALARM_NFPA72", 12, "Patriot Fire Protection", "Satisfactory"),
    ("US_SPRINKLER_NFPA25", 12, "Patriot Fire Protection", "Satisfactory"),
    ("US_FIRE_EXT_NFPA10", 12, "Patriot Fire Protection", "Satisfactory"),
    ("US_FIRE_DOOR_NFPA80", 12, "Patriot Fire Protection", "Deficiencies noted"),
    ("US_EMERGENCY_LIGHT_NFPA101", 12, "Capitol Electrical Contractors", "Satisfactory"),
    ("US_GENERATOR_NFPA110", 12, "Capitol Electrical Contractors", "Satisfactory"),
    ("US_BOILER_INSPECTION", 12, "Hudson Mechanical Services", "Satisfactory"),
    ("US_BACKFLOW", 12, "Hudson Mechanical Services", "Pass"),
    ("US_LEGIONELLA_ASHRAE188", 12, "AquaSafe Water Management", "Plan current"),
    ("US_ASBESTOS_OM", 36, "Metro Environmental Consultants", "Program in place"),
]
#: Days from today to expiry, per building - a spread on purpose: current, expiring soon and lapsed.
EXPIRY_OFFSET_DAYS = {
    "US_FIRE_ALARM_NFPA72": (142, 27), "US_SPRINKLER_NFPA25": (-14, 203), "US_FIRE_EXT_NFPA10": (61, 9),
    "US_FIRE_DOOR_NFPA80": (18, 266), "US_EMERGENCY_LIGHT_NFPA101": (233, -21), "US_GENERATOR_NFPA110": (95, 158),
    "US_BOILER_INSPECTION": (37, 311), "US_BACKFLOW": (189, 44), "US_LEGIONELLA_ASHRAE188": (277, -3),
    "US_ASBESTOS_OM": (640, 912),
}
#: Work-order titles by the trade of the asset they are raised on - a leak on a switchgear reads as nonsense.
FAULTS = {
    "Mechanical": [("Chilled water leak at {a}", "medium"), ("{a} tripped on high head pressure", "high"),
                   ("Vibration and noise from {a}", "medium"), ("{a} failed to start after utility outage", "high"),
                   ("Tenant hot/cold complaint traced to {a}", "medium"), ("Filter change - {a}", "low"),
                   ("Quarterly service - {a}", "low"), ("Fault alarm on {a}", "medium"), ("Sensor calibration - {a}", "low"),
                   ("Annual inspection - {a}", "low")],
    "Lifts": [("Leveling fault - {a}", "high"), ("Door reopening fault - {a}", "medium"), ("Entrapment call-out - {a}", "high"),
              ("Noise from machine room - {a}", "medium"), ("Monthly maintenance - {a}", "low"), ("Annual inspection - {a}", "low")],
    "Fire": [("Fault alarm on {a}", "high"), ("Trouble signal on {a}", "medium"), ("Low suction pressure on {a}", "high"),
             ("Quarterly service - {a}", "low"), ("Annual inspection - {a}", "low")],
    "Electrical": [("Breaker trip on {a}", "high"), ("{a} failed weekly load test", "high"), ("Battery charger fault on {a}", "medium"),
                   ("Thermal scan hot spot on {a}", "medium"), ("Quarterly service - {a}", "low"), ("Annual inspection - {a}", "low")],
    "Plumbing": [("Pressure drop across {a}", "medium"), ("Leak at {a}", "medium"), ("Annual inspection - {a}", "low")],
}
#: Parts of each asset type, for the equipment register: (component, manufacturer, model).
COMPONENTS = {
    "AHU": [("Supply fan motor", "Baldor", "EM4314T"), ("Supply fan VFD", "ABB", "ACH580"), ("Cooling coil", "Trane", "Type W")],
    "CHILLER": [("Compressor", "Carrier", "19XR-5"), ("Condenser water pump VFD", "Danfoss", "VLT HVAC FC-102")],
    "TOWER": [("Fan motor", "WEG", "W22 NEMA Premium"), ("Basin heater", "Chromalox", "TLC")],
    "BOILER": [("Burner", "Power Flame", "NVC"), ("Feedwater pump", "Grundfos", "CR 5")],
    "PUMP": [("Motor", "Baldor", "EM3710T"), ("Variable speed drive", "ABB", "ACH580")],
    "ELEV": [("Traction machine", "Otis", "Gen2 machine"), ("Elevator controller", "Otis", "LCB II"), ("Door operator", "Otis", "AT400")],
    "FIRE": [("Loop card", "Notifier", "LCM-320"), ("Standby battery set", "Power-Sonic", "PS-12550")],
    "GEN": [("Automatic transfer switch", "ASCO", "7000 Series"), ("Battery charger", "SENS", "NRG22")],
    "SWGR": [("Main breaker", "Eaton", "Magnum DS 4000A"), ("Power quality meter", "Eaton", "PXM 4000")],
    "BACKFLOW": [("Test cock set", "Watts", "TK-9A")],
}
ELEVATOR_OFFSET = {"ELEV-01": 119, "ELEV-02": -27}  # one elevator's annual inspection has lapsed


def uid(key: str) -> uuid.UUID:
    return uuid.uuid5(NS, key)


def status_for(expiry: date) -> tuple[str, int]:
    days = (expiry - TODAY).days
    return ("Lapsed" if days <= 0 else "Expiring Soon" if days <= 30 else "Current"), days


def synthetic(extra: dict | None = None) -> str:
    return json.dumps({"synthetic": True, "seed": SEED, **(extra or {})})


_TEXT = ("text", "character varying", "character")
_NUMBER = ("numeric", "double precision", "real", "integer", "bigint", "smallint")


class USSeeder(_Base):
    """The base seeder's inserts, with each value coerced to its column's type in THIS database:
    hoistra_test keeps some numbers as text (buildings.latitude) and some codes as numbers."""

    async def insert(self, table: str, row: dict, conflict: str = "") -> None:
        types = await self._types(table)
        fixed = {}
        for k, v in row.items():
            t = types.get(k)
            if v is None or t is None:
                fixed[k] = v
            elif t in _TEXT and not isinstance(v, str):
                fixed[k] = str(v)
            elif t in _NUMBER and isinstance(v, str):
                try:
                    fixed[k] = float(v) if t in ("numeric", "double precision", "real") else int(float(v))
                except ValueError:
                    fixed[k] = None
            elif t in ("integer", "bigint", "smallint") and isinstance(v, float):
                fixed[k] = int(round(v))
            elif t == "uuid" and isinstance(v, str):
                fixed[k] = uuid.UUID(v)
            else:
                fixed[k] = v
        await super().insert(table, fixed, conflict)

    async def _types(self, table: str) -> dict:
        cache = self.__dict__.setdefault("_type_cache", {})
        if table not in cache:
            rows = await self.c.fetch("SELECT column_name, data_type FROM information_schema.columns "
                                      "WHERE table_schema='plenum_cafm' AND table_name=$1", table)
            cache[table] = {r["column_name"]: r["data_type"] for r in rows}
        return cache[table]

    # ── the buildings ────────────────────────────────────────────────────────────────
    async def portfolio(self) -> None:
        for b in BUILDINGS:
            await self.insert("sites", {
                "site_id": b["code"], "site_name": b["name"], "site_code": b["code"], "city": b["city"], "country": "United States",
                "timezone": b["tz"], "status": "active", "site_type": "Commercial", "floors": str(b["floors"]),
                "gfa_sqm": str(int(b["gia_m2"])), "postcode": b["postcode"], "name": b["name"], "region": b["region"],
                "building_name": b["name"], "building_code": b["code"], "country_code": "US", "use_type": "Commercial",
                "metering_route": "Utility interval meters + BMS sub-meters", "metering_granularity": "sub-metered",
                "benchmark_standard": b["benchmark"], "benchmark_kwh_per_m2": round(94.7 * KBTU_FT2_TO_KWH_M2, 1),
                "eui_kwh_per_m2": b["eui"], "hoist_score": b["hoist"], "address": b["address"], "created_at": NOW.replace(tzinfo=None),
            }, "(site_id)")
            await self.insert("locations", {
                "id": b["location_id"], "organization_id": ORG_ID, "name": f"{b['name']} - site", "type": "site", "level": 0,
                "address": b["address"], "city": b["city"], "country": "United States", "timezone": b["tz"],
                "site_id": b["code"], "building_id": b["id"], "country_code": "US", "region": b["region"], "postcode": b["postcode"],
                "created_at": NOW.replace(tzinfo=None), "updated_at": NOW,
            })
            await self.insert("buildings", {
                "building_id": b["id"], "site_id": b["code"], "location_id": b["location_id"], "name": b["name"],
                "primary_use": "Commercial", "floors": b["floors"], "gross_area_sqft": b["gfa_sqft"], "eui_kwh_m2": b["eui"],
                "building_code": b["code"], "hoist_score": b["hoist"], "organization_id": ORG_ID,
                "address_line": b["address_line"], "city": b["city"], "country": "United States", "country_code": "US",
                "latitude": b["lat"], "longitude": b["lon"],
                "raw_metadata": synthetic({"country_code": "US", "state": b["state"], "city": b["city"], "year_built": b["year_built"],
                                           "note": "Real address and size from the city's registers; operational data is synthetic."}),
                "created_at": NOW, "updated_at": NOW,
            }, "(building_id)")
            await self.insert("building_energy_profiles", {
                "id": uid(f"profile:{b['code']}"), "organization_id": ORG_ID, "building_id": b["id"], "gia_m2": b["gia_m2"],
                "building_type": "office", "tm46_electricity_benchmark": round(b["elec_eui"] * 1.15, 1),
                "tm46_gas_benchmark": round(b["heat_eui"] * 1.15, 1), "created_at": NOW, "updated_at": NOW,
            }, "(building_id)")
            b["sections"] = []
            for name, stype, share, ref in (("Mechanical floors and plant", "plant", 0.05, 260.0),
                                            ("Retail and lobby", "retail", 0.07, 330.0),
                                            ("Office floors", "office", 0.88, b["elec_eui"])):
                sid = uid(f"section:{b['code']}:{stype}")
                b["sections"].append((sid, stype))
                await self.insert("building_sections", {
                    "section_id": sid, "organization_id": ORG_ID, "building_id": b["id"], "name": name, "section_type": stype,
                    "gross_area_m2": round(b["gia_m2"] * share, 2), "reference_eui_kwh_m2": ref,
                    "reference_source": f"ENERGY STAR / CBECS {stype}", "created_at": NOW, "updated_at": NOW,
                })
            for m in range(12):
                month = (date(TODAY.year, TODAY.month, 1) - timedelta(days=30 * m)).replace(day=1)
                season = (1 + math.cos(2 * math.pi * (month.month - 1) / 12)) / 2  # 1 in January, 0 in July
                await self.insert("weather_degree_days", {
                    "id": uid(f"wdd:{b['code']}:{month.isoformat()}"), "organization_id": ORG_ID, "building_id": b["id"], "month": month,
                    "hdd": round(20 + 520 * season, 1), "cdd": round(260 * (1 - season), 1), "base_temp_c": 18.3,
                    "station": "synthetic", "source": "manual", "created_at": NOW,
                })

    # ── vendors ──────────────────────────────────────────────────────────────────────
    async def vendors(self) -> None:
        self.vendor_ids, self.contracts = {}, {}
        for code, name, trade, city, accreditation, day_rate in VENDORS:
            vid = uid(f"vendor:{code}")
            self.vendor_ids[code] = vid
            await self.insert("vendors", {
                "id": vid, "organization_id": ORG_ID, "vendor_name": name, "vendor_code": code, "city": city, "country": "US",
                "phone": f"+1 212 555 {h(code, 9000) + 1000:04d}", "website": f"https://{code.lower()}.example",
                "status": "active", "block_state": "Clear", "notes": f"{trade} contractor · synthetic test vendor · {SEED}",
                "created_at": NOW.replace(tzinfo=None), "updated_at": NOW.replace(tzinfo=None),
            }, "(organization_id, vendor_code)")
            await self.insert("vendor_contacts", {
                "id": uid(f"contact:{code}"), "vendor_id": vid, "name": f"{trade} account manager", "designation": "Account manager",
                "email": f"accounts@{code.lower()}.example", "phone": f"+1 202 555 {h(code + 'm', 9000) + 1000:04d}",
            })
            cname = f"{trade} PPM & reactive - US portfolio"
            cid = uid(f"contract:{code}")
            self.contracts[code] = cid
            start = date(2025, 7, 1) + timedelta(days=h(cname, 90))
            await self.insert("vendor_contracts", {
                "id": cid, "organization_id": ORG_ID, "vendor_id": vid, "contract_name": cname, "contract_start": start,
                "contract_end": start.replace(year=start.year + 3), "contract_value": 240000 + h(cname + "v", 60) * 5000,
                "status": "active", "country_code": "US", "service_scope": f"{trade} planned and reactive maintenance",
                "visits_per_year": {"Lifts": 12, "Fire": 4, "Electrical": 4, "Mechanical": 12}[trade],
                "sla_terms": json.dumps({"p1_response_h": 2, "p2_response_h": 8, "p3_response_h": 48, "p1_complete_h": 8,
                                         "p2_complete_h": 48, "p3_complete_h": 120, "currency": "USD"}),
                "created_at": NOW.replace(tzinfo=None),
            })
            # Draft terms: a person confirms a contract on the Vendors page; a seed never does.
            await self.insert("contract_sla_parameters", {
                "id": uid(f"sla:{code}"), "organization_id": ORG_ID, "vendor_id": vid, "contract_id": cid, "contract_ref": cname,
                "status": "draft", "signed_date": start,
                "sla_response_p1_hours": 2.0, "sla_response_p2_hours": 8.0, "sla_response_p3_hours": 48.0, "sla_response_p4_hours": 120.0,
                "sla_completion_p1_hours": 8.0, "sla_completion_p2_hours": 48.0, "sla_completion_p3_hours": 120.0, "sla_completion_p4_hours": 336.0,
                "labour_day_rate": float(day_rate), "labour_hour_rate": round(day_rate / 8, 2), "overtime_rate": round(day_rate / 8 * 1.5, 2),
                "call_out_rate": 350.0, "payment_terms": "Net 30",
                "task_criticality_json": json.dumps({"L1": "Life safety / code-required / critical plant failure", "L2": "Business critical", "L3": "Routine"}),
                "created_at": NOW, "updated_at": NOW,
            })
            for kind, days_off in ((accreditation, VENDOR_CERT_DAYS[code][0]), ("US_GL_INSURANCE", VENDOR_CERT_DAYS[code][1])):
                expiry = TODAY + timedelta(days=days_off)
                status, days = status_for(expiry)
                await self.insert("compliance_certificates", {
                    "id": uid(f"cert:vendor:{code}:{kind}"), "org_id": ORG_ID, "organization_id": ORG_ID,
                    "certificate_ref": f"{kind}-{code}", "cert_type": kind, "certificate_type_code": kind,
                    "certificate_number": f"{kind}-{code}-{expiry.year}",
                    "issuer": {"US_EPA_608": "US EPA", "US_STATE_CONTRACTOR_LICENSE": "State licensing board",
                               "US_NICET_FIRE": "NICET", "US_GL_INSURANCE": "Commercial insurer"}[kind],
                    "issue_date": expiry.replace(year=expiry.year - 1), "expiry_date": expiry, "next_due_date": expiry,
                    "inspection_frequency_months": 12, "result": "Insured" if kind == "US_GL_INSURANCE" else "Registered",
                    "remedial_status": "Closed", "cert_scope": "Vendor", "country_code": "US", "status": status,
                    "days_to_expiry": days, "insurance_risk_flag": kind == "US_GL_INSURANCE" and days <= 30, "vendor_id": vid,
                    "raw_metadata": synthetic({"vendor_name": name}), "created_at": NOW, "updated_at": NOW,
                })

    # ── assets and parts ─────────────────────────────────────────────────────────────
    async def assets(self) -> None:
        self.assets = {}
        for b in BUILDINGS:
            b["assets"] = []
            plant = next(s for s in b["sections"] if s[1] == "plant")[0]
            for tcode, name, make, model, crit, life, value, vcode, trade, category in ASSETS:
                code = f"{b['code']}-{tcode}"
                aid = uid(f"asset:{code}")
                grade = 1 + h(code + "grade", 5)
                installed = date(2008 + h(code + "y", 15), 1 + h(code + "m", 12), 1 + h(code + "d", 28))
                warranty = installed.replace(year=installed.year + (5 if trade in ("Lifts", "Electrical") else 2))
                await self.insert("assets", {
                    "id": aid, "organization_id": ORG_ID, "location_id": b["location_id"], "asset_name": name, "asset_code": code,
                    "serial_number": f"SN-{h(code, 10**7):07d}", "manufacturer": make, "make": make, "model": model, "model_number": model,
                    "installation_date": installed, "warranty_expiry": warranty, "status": "active", "is_online": True, "is_site": False,
                    "criticality": crit, "health_score": max(20, 100 - grade * 15 - h(code + "h", 10)), "condition_score": grade,
                    "condition_updated_at": NOW - timedelta(days=h(code + "cu", 120)),
                    "condition_provenance": json.dumps({"source": SEED, "graded_by": "seed"}), "building_id": b["id"],
                    "building_code": b["code"], "site_name": b["name"], "category": category,
                    "section_id": plant if trade in ("Mechanical", "Electrical", "Plumbing") else None,
                    "replacement_value": float(value), "replacement_currency": "USD", "design_life_years": float(life),
                    "wear_coefficient": 1.0, "vendor_id": str(self.vendor_ids[vcode]), "vendor_name": dict((v[0], v[1]) for v in VENDORS)[vcode],
                    "notes": f"{trade} · maintained by {vcode} · synthetic · {SEED}", "raw_metadata": synthetic({"trade": trade}),
                    "created_at": NOW.replace(tzinfo=None), "updated_at": NOW.replace(tzinfo=None),
                }, "(id)")
                a = {"id": aid, "code": code, "tcode": tcode, "name": name, "vendor": vcode, "trade": trade, "category": category,
                     "grade": grade, "building": b}
                b["assets"].append(a)
                self.assets[code] = a
                if tcode.split("-")[0] in ("CHILLER", "BOILER", "PUMP", "TOWER"):
                    for k in range(6):
                        when = NOW - timedelta(days=7 * k + h(code + str(k), 5))
                        for rtype, unit, base in (("pressure", "psi", 62.0),
                                                  ("temperature_supply", "°F", 180.0 if "BOILER" in tcode else 44.0)):
                            drift = (grade - 1) * 0.08 * (k / 6.0)
                            await self.insert("asset_readings", {
                                "id": uid(f"reading:{code}:{rtype}:{k}"), "organization_id": ORG_ID, "asset_id": aid,
                                "reading_type": rtype, "unit": unit, "recorded_at": when.replace(tzinfo=None),
                                "value": round(base * (1 + drift) * (0.97 + 0.06 * hf(code + rtype + str(k))), 2),
                            })
        self.parts = []
        for code, name, price, supplier, months, stock, reorder in (
                ("US-PRT-AHU-BELT", "AHU fan belt set", 260.0, "USMECH", 12, 8, 4),
                ("US-PRT-CHW-SEAL", "Chilled water pump seal kit", 480.0, "USMECH", 18, 1, 2),
                ("US-PRT-ELEV-DOOR", "Elevator door operator board", 3400.0, "USELEV", 24, 0, 1),
                ("US-PRT-SMOKE-DET", "Addressable smoke detector", 115.0, "USFIRE", 36, 40, 25),
                ("US-PRT-GEN-FILTER", "Generator fuel filter set", 320.0, "USELEC", 12, 3, 2)):
            pid = uid(f"part:{code}")
            self.parts.append((pid, code, price))
            await self.insert("spare_parts", {
                "id": pid, "organization_id": ORG_ID, "part_name": name, "part_code": code, "description": f"{name} · synthetic · {SEED}",
                "unit_price": price, "stock_quantity": stock, "reorder_level": reorder, "max_quantity": reorder * 4, "unit_of_measure": "each",
                "supplier_id": self.vendor_ids[supplier], "warranty_months": months,
                "created_at": NOW.replace(tzinfo=None), "updated_at": NOW.replace(tzinfo=None),
            }, "(organization_id, part_code)")

    # ── building certificates ────────────────────────────────────────────────────────
    async def certificates(self) -> None:
        for i, b in enumerate(BUILDINGS):
            certs = [(t, m, iss, res, None) for t, m, iss, res in BUILDING_CERTS]
            certs += [("US_ELEVATOR_A17", 12, "Liberty Elevator Co. (QEI inspector)", None, a) for a in b["assets"] if a["tcode"].startswith("ELEV")]
            for tcode, months, issuer, result, asset in certs:
                offset = ELEVATOR_OFFSET[asset["tcode"]] if asset else EXPIRY_OFFSET_DAYS[tcode][i]
                expiry = TODAY + timedelta(days=offset)
                issued = expiry - timedelta(days=int(months * 30.4))
                status, days = status_for(expiry)
                key = f"{b['code']}:{tcode}" + (f":{asset['tcode']}" if asset else "")
                doc_id = uid(f"doc:{key}")
                await self.insert("documents", {
                    "document_id": doc_id, "building_id": b["id"], "doc_type": "compliance_certificate",
                    "title": f"{tcode} - {b['name']}" + (f" - {asset['name']}" if asset else ""),
                    "file_name": f"{b['code']}_{tcode}_{issued.isoformat()}.pdf",
                    "uploaded_at": datetime.combine(issued, datetime.min.time(), tzinfo=timezone.utc), "created_at": NOW,
                }, "(document_id)")
                res = result or ("Satisfactory" if days > 0 else "Annual inspection overdue")
                await self.insert("compliance_certificates", {
                    "id": uid(f"cert:{key}"), "org_id": ORG_ID, "organization_id": ORG_ID,
                    "certificate_ref": f"{tcode}-{key.split(':', 1)[0]}-{issued.year}" + (f"-{asset['tcode']}" if asset else ""),
                    "cert_type": tcode, "certificate_type_code": tcode,
                    "certificate_number": f"{tcode}-{b['code']}-{issued.year}" + (f"-{asset['tcode']}" if asset else ""),
                    "issuer": issuer, "issue_date": issued, "expiry_date": expiry, "next_due_date": expiry, "inspection_frequency_months": months,
                    "result": res, "remedial_status": "Open" if res == "Deficiencies noted" else "Closed",
                    "remedial_actions": "Two stair doors fail to self-close; replace closers on floors 12 and 31" if res == "Deficiencies noted" else None,
                    "cert_scope": "Building", "country_code": "US", "status": status, "days_to_expiry": days, "insurance_risk_flag": days <= 0,
                    "document_id": doc_id, "source_document_id": doc_id, "building_id": b["id"], "building_name": b["name"],
                    "building_reference": b["code"], "site_ref": b["code"], "region": b["region"],
                    "asset_id": asset["id"] if asset else None, "vendor_id": self.vendor_ids["USELEV"] if asset else None,
                    "raw_metadata": synthetic({"site_label": b["name"]}), "created_at": NOW, "updated_at": NOW,
                })

    # ── work orders, planned visits, inspections ─────────────────────────────────────
    async def work(self) -> None:
        self.wos = []
        for b in BUILDINGS:
            for k in range(60):
                a = b["assets"][h(f"{b['code']}:wo:{k}:asset", len(b["assets"]))]
                faults = FAULTS[a["trade"]]
                title_t, prio = faults[h(f"{b['code']}:wo:{k}:fault", len(faults))]
                raised = NOW - timedelta(days=3 + h(f"{b['code']}:wo:{k}:when", 360), hours=h(f"{b['code']}{k}", 10))
                r = h(f"{b['code']}:wo:{k}:state", 100)
                status = ("Completed" if r < 72 else "In progress" if r < 82 else "Scheduled" if r < 90
                          else "Awaiting parts" if r < 95 else "open")
                planned = title_t.startswith(("Quarterly", "Monthly", "Filter", "Annual", "Sensor"))
                wo_type = "Inspection" if title_t.startswith("Annual") else "Planned" if planned else "Reactive"
                resp_h = {"high": 1.5, "medium": 6, "low": 30}[prio] * (0.6 + 0.9 * hf(f"{b['code']}{k}:r"))
                attend = raised + timedelta(hours=resp_h)
                sla_due = raised + timedelta(hours={"high": 8, "medium": 48, "low": 120}[prio])
                completed = attend + timedelta(hours=2 + h(f"{b['code']}{k}:c", 60)) if status == "Completed" else None
                est = 800 + h(f"{b['code']}{k}:est", 7200)
                actual = round(est * (0.85 + 0.35 * hf(f"{b['code']}{k}:act")), 2) if completed else None
                first_fix = completed is not None and h(f"{b['code']}{k}:ff", 100) < 80
                wo_id = uid(f"wo:{b['code']}:{k}")
                vendor = self.vendor_ids[a["vendor"]]
                title = title_t.format(a=a["name"])
                await self.insert("work_orders", {
                    "id": wo_id, "organization_id": ORG_ID, "asset_id": a["id"], "location_id": b["location_id"], "building_id": b["id"],
                    "building_code": b["code"], "wo_code": f"WO-{b['code']}-{k + 1:03d}", "title": title,
                    "description": f"{title} - reported by building engineer (synthetic).", "priority": prio, "status": status,
                    "wo_type": wo_type, "maintenance_type": "planned" if planned else "reactive", "vendor_id": vendor,
                    "assigned_vendor": vendor, "vendor": a["vendor"], "vendor_name": dict((v[0], v[1]) for v in VENDORS)[a["vendor"]],
                    "asset": a["name"], "asset_code": a["code"], "asset_name": a["name"], "asset_category": a["category"],
                    "estimated_cost": float(est), "actual_cost": actual, "currency": "USD",
                    "estimated_hours": round(2 + h(f"{b['code']}{k}:eh", 6) * 0.5, 1),
                    "actual_hours": round((completed - attend).total_seconds() / 3600, 1) if completed else None,
                    "created_at": raised.replace(tzinfo=None), "raised_at": raised, "reported_at": raised,
                    "responded_at": attend - timedelta(minutes=20), "attended_at": attend,
                    "completed_at": completed.replace(tzinfo=None) if completed else None, "closed_at": completed,
                    "sla_due_at": sla_due.replace(tzinfo=None), "first_fix": first_fix if completed else None,
                    "recall": (not first_fix) if completed else None, "return_visit": (not first_fix) if completed else None,
                    "conflict_flag": False, "inspection_required": prio == "high" and status != "Completed",
                    "updated_at": (completed or attend).replace(tzinfo=None), "notes": f"synthetic · {SEED}",
                    "contract_id": self.contracts.get(a["vendor"]),
                })
                part = None
                if completed and k % 6 == 0 and self.parts:
                    pid, pcode, price = part = self.parts[h(f"{b['code']}{k}:part", len(self.parts))]
                    await self.insert("work_order_parts", {
                        "id": uid(f"wop:{b['code']}:{k}"), "work_order_id": wo_id, "part_id": pid, "asset_id": a["id"], "quantity_used": 1,
                        "unit_cost": price, "fitted_at": completed.date(), "warranty_expiry": completed.date().replace(year=completed.year + 1),
                        "invoiced_value": round(price * 1.3, 2), "currency": "USD",
                    })
                self.wos.append({"id": wo_id, "code": f"WO-{b['code']}-{k + 1:03d}", "building": b, "asset": a, "title": title,
                                 "status": status, "completed": completed,
                                 "hours": round((completed - attend).total_seconds() / 3600, 1) if completed else None, "part": part})
            for a in b["assets"]:
                freq, step, n = (("Monthly", 30, 18) if a["tcode"].startswith(("ELEV", "CHILLER", "AHU"))
                                 else ("Quarterly", 91, 6))
                for i in range(n):
                    sched = TODAY + timedelta(days=step * 3) - timedelta(days=step * i + h(f"{a['code']}:v:{i}", 9))
                    future = sched > TODAY
                    r = h(f"{a['code']}:visit:{i}", 100)
                    status = "Scheduled" if future else ("Completed" if r < 84 else "Missed" if r < 93 else "Deferred")
                    var = (h(f"{a['code']}:var:{i}", 21) - 6) if status == "Completed" else None
                    await self.insert("ppm_visits", {
                        "id": uid(f"visit:{a['code']}:{i}"), "organization_id": ORG_ID, "vendor_id": self.vendor_ids[a["vendor"]],
                        "contract_id": self.contracts.get(a["vendor"]), "asset_id": a["id"], "asset_code": a["code"],
                        "ppm_ref": f"PPM-{a['code']}-{i + 1:02d}", "frequency": freq, "scheduled_date": sched,
                        "completed_date": (sched + timedelta(days=var)) if var is not None else None, "tolerance_days": 14,
                        "variance_days": var, "within_tolerance": (abs(var) <= 14) if var is not None else None, "status": status,
                        "source": SEED, "raw_metadata": synthetic(), "deferred": status == "Deferred",
                        "deferred_to": (sched + timedelta(days=21)) if status == "Deferred" else None,
                        "deferral_reason": "Tenant shutdown window not agreed" if status == "Deferred" else None,
                        "building_code": b["code"], "task": f"{freq} PPM - {a['name']}",
                        "vendor_name": dict((v[0], v[1]) for v in VENDORS)[a["vendor"]],
                        "score_month": sched.replace(day=1), "created_at": NOW, "updated_at": NOW,
                    })
            for j, a in enumerate(sorted(b["assets"], key=lambda x: -x["grade"])[:5]):
                risk = "High" if a["grade"] >= 4 else "Medium" if a["grade"] == 3 else "Low"
                await self.insert("inspections", {
                    "id": uid(f"inspection:{a['code']}"), "asset_id": a["id"], "asset_code": a["code"], "inspector": "Building engineer",
                    "inspection_date": TODAY - timedelta(days=9 + 15 * j), "finding_type": "Condition", "risk_level": risk,
                    "observations": {"High": "Excessive wear and intermittent faults; efficiency below commissioned figure",
                                     "Medium": "Ageing components; performance drifting from design",
                                     "Low": "Serviceable; minor cosmetic wear"}[risk],
                    "recommendation": {"High": "Plan replacement within 12 months; increase PPM frequency",
                                       "Medium": "Overhaul at next service", "Low": "Monitor at routine PPM"}[risk],
                    "corrective_action": risk != "Low", "source_file": SEED,
                    "findings_jsonb": json.dumps({"grade": a["grade"], "synthetic": True}), "created_at": NOW,
                })

    # ── energy ───────────────────────────────────────────────────────────────────────
    async def energy(self) -> None:
        self.meter_list = []
        for b in BUILDINGS:
            meters = [("electricity", False, None, None, b["elec_eui"] * 0.72, b["tariff_elec"], 0.29),
                      ("gas", False, None, None, b["heat_eui"], b["tariff_heat"], 0.18)]
            plant = next(s for s in b["sections"] if s[1] == "plant")[0]
            for a in [x for x in b["assets"] if x["tcode"].split("-")[0] in ("CHILLER", "AHU", "ELEV")][:3]:
                meters.append(("electricity", True, a["id"], plant, b["elec_eui"] * 0.09, b["tariff_elec"], 0.29))
            for i, (fuel, sub, asset_id, section, eui, tariff, carbon) in enumerate(meters):
                mid = uid(f"meter:{b['code']}:{fuel}:{i}")
                ident = f"{b['code']}-{fuel[:1].upper()}{i}"
                await self.insert("energy_meters", {
                    "id": mid, "organization_id": ORG_ID, "building_id": b["id"], "asset_id": asset_id, "meter_type": fuel,
                    "mpan": ident if fuel == "electricity" else None, "mprn": ident if fuel == "gas" else None,
                    "tariff_gbp_per_kwh": tariff, "carbon_kg_per_kwh": carbon, "is_sub_meter": sub, "active": True, "section_id": section,
                    "raw_metadata": synthetic({"simulate": True, "currency": "USD", "heating_source": b["heat_label"] if fuel == "gas" else None,
                                               "sim_note": "half-hourly synthetic feed"}),
                    "created_at": NOW, "updated_at": NOW,
                }, "(id)")
                annual_kwh = eui * (0.9 + 0.3 * hf(f"{mid}:factor")) * b["gia_m2"]
                self.meter_list.append({"id": mid, "building": b, "fuel": fuel, "sub": sub, "asset_id": asset_id, "ident": ident})
                if not self.apply or await self.c.fetchval(
                        "SELECT EXISTS (SELECT 1 FROM plenum_cafm.meter_readings WHERE meter_id = $1)", mid):
                    continue
                self.note("meter_readings (half-hourly rows)", 365 * 48)
                await self.c.execute("""
                    INSERT INTO plenum_cafm.meter_readings
                        (id, organization_id, meter_id, reading_at, period_minutes, consumption_kwh, source, quality_flag, created_at)
                    SELECT gen_random_uuid(), $2::uuid, $1::uuid, ts, 30,
                           round(($3::numeric
                             * CASE WHEN $4::text = 'gas'
                                    THEN (0.30 + 1.40 * (1 + cos(2 * pi() * (extract(doy FROM ts) - 15) / 365.25)) / 2)
                                         * (CASE WHEN extract(hour FROM ts) BETWEEN 5 AND 21 THEN 1.25 ELSE 0.5 END)
                                    ELSE (CASE WHEN extract(isodow FROM ts) >= 6 THEN 0.55 ELSE 1.0 END)
                                         * (CASE WHEN extract(hour FROM ts) BETWEEN 7 AND 19 THEN 1.45 ELSE 0.55 END)
                                         * (0.90 + 0.20 * (1 - cos(2 * pi() * (extract(doy FROM ts) - 15) / 365.25)) / 2)
                               END
                             * (0.94 + 0.12 * (('x' || substr(md5($1::text || ts::text), 1, 6))::bit(24)::int % 1000) / 1000.0)
                           )::numeric, 3),
                           'simulator', NULL, now()
                      FROM generate_series($5::timestamptz - interval '365 days', $5::timestamptz - interval '30 minutes', interval '30 minutes') AS ts
                    ON CONFLICT (meter_id, reading_at) DO NOTHING""",
                    str(mid), str(ORG_ID), annual_kwh / (365 * 48), fuel, NOW.replace(minute=0, second=0, microsecond=0))
            main = uid(f"meter:{b['code']}:electricity:0")
            for kind, pct, kwh, days_ago in (("weekend_spike", 31.0, 18500.0, 5), ("nonocc_spike", 24.0, 12800.0, 12)):
                usd = round(kwh * b["tariff_elec"], 2)
                await self.insert("energy_anomalies", {
                    "id": uid(f"anomaly:{b['code']}:{kind}"), "organization_id": ORG_ID, "building_id": b["id"], "meter_id": main,
                    "anomaly_type": kind, "detected_at": NOW - timedelta(days=days_ago), "window_start": NOW - timedelta(days=days_ago + 7),
                    "window_end": NOW - timedelta(days=days_ago), "metric_pct": pct, "excess_kwh": kwh,
                    "annualised_excess_kwh": kwh * 52 / 7 * 0.6, "financial_gbp": usd, "tariff_used": b["tariff_elec"], "currency": "USD",
                    "status": "open", "detail_json": synthetic({"note": f"{kind} on the main electricity supply"}),
                    "created_at": NOW, "updated_at": NOW,
                })
                await self.insert("approvals_queue_items", {
                    "id": uid(f"queue:{b['code']}:{kind}"), "organization_id": ORG_ID, "source_feature": "E", "item_type": "energy_anomaly",
                    "summary": f"{b['name']}: {kind.replace('_', ' ')} on main supply, +{pct:.0f}% (${usd:,.0f})",
                    "severity": "medium" if pct < 30 else "high", "status": "pending", "related_entity_type": "energy_anomaly",
                    "related_entity_id": uid(f"anomaly:{b['code']}:{kind}"),
                    "payload": synthetic({"building": b["name"], "anomaly_type": kind}), "created_at": NOW, "updated_at": NOW,
                })

    # ── the building graph the record page reads (added 4 Dec 2026) ──────────────────
    async def retitle(self) -> None:
        """Work orders written by the first run took any title; give each its trade's title."""
        for w in self.wos:
            if self.apply:
                await self.c.execute(
                    "UPDATE plenum_cafm.work_orders SET title = $2, description = $3 "
                    "WHERE id = $1 AND title <> $2 AND notes LIKE $4",
                    w["id"], w["title"], f"{w['title']} - reported by building engineer (synthetic).", f"%{SEED}%")
            self.note("work_orders retitled (checked)")

    async def floors_spaces(self) -> None:
        for b in BUILDINGS:
            per = round(b["gfa_sqft"] / b["floors"], 2)
            for lv in range(1, b["floors"] + 1):
                fid = uid(f"floor:{b['code']}:{lv}")
                await self.insert("floors", {
                    "floor_id": fid, "building_id": b["id"], "level": lv, "name": "Lobby" if lv == 1 else f"Floor {lv}",
                    "gross_area_sqft": per, "floor_type": "lobby" if lv == 1 else "office", "level_index": lv,
                    "description": f"synthetic · {SEED}", "organization_id": ORG_ID, "created_at": NOW,
                }, "(floor_id)")
                for sname, stype, share in ((f"Office suite {lv}A" if lv > 1 else "Main lobby", "Office" if lv > 1 else "Lobby", 0.84),
                                            (f"Core and services - floor {lv}", "Core", 0.16)):
                    await self.insert("spaces", {
                        "space_id": uid(f"space:{b['code']}:{lv}:{stype}"), "floor_id": fid, "building_id": b["id"],
                        "name": sname, "space_type": stype, "gross_area_sqft": round(per * share, 2),
                        "capacity_persons": int(per * share / 150) if stype == "Office" else None,
                        "notes": f"synthetic · {SEED}", "organization_id": ORG_ID, "created_at": NOW,
                    }, "(space_id)")

    async def graph_meters(self) -> None:
        """The same meters the Energy page reads, in the graph's own meters table (same ids)."""
        for m in self.meter_list:
            b = m["building"]
            if m["sub"]:
                asset = next(a for a in b["assets"] if a["id"] == m["asset_id"])
                name, serves = f"Sub-meter - {asset['name']}", asset["name"]
            elif m["fuel"] == "gas":
                name, serves = f"Heating supply - {b['heat_label'].lower()}", "Whole building heating"
            else:
                name, serves = "Main incoming electricity (utility)", "Whole building"
            await self.insert("meters", {
                "meter_id": m["id"], "asset_id": str(m["asset_id"]) if m["asset_id"] else None, "building_id": b["id"],
                "meter_type": m["fuel"], "mpan_mprn": m["ident"], "unit": "kWh", "amr_enabled": True,
                "data_provenance": f"synthetic · {SEED}", "install_date": date(2019, 1, 1), "interval": "half-hourly",
                "make_model": "Schneider PowerLogic ION9000" if m["fuel"] == "electricity" else "Itron utility meter",
                "name": name, "reading_type": "interval consumption", "serves": serves, "utility": m["fuel"],
                "organization_id": ORG_ID, "created_at": NOW,
            }, "(meter_id)")

    async def equipment(self) -> None:
        for b in BUILDINGS:
            for a in b["assets"]:
                kind = a["tcode"].split("-")[0]
                for n, (comp, make, model) in enumerate(COMPONENTS.get(kind, [])):
                    await self.insert("equipment", {
                        "equipment_id": uid(f"equipment:{a['code']}:{n}"), "asset_id": str(a["id"]),
                        "name": f"{a['name']} - {comp}", "manufacturer": make, "model": model,
                        "serial": f"EQ-{h(a['code'] + comp, 10**6):06d}",
                        "installed_on": date(2010 + h(a["code"] + comp, 14), 1 + h(comp, 12), 1), "created_at": NOW,
                    }, "(equipment_id)")

    async def contracts_per_building(self) -> None:
        """A contract per vendor PER BUILDING, each filed as a document of that building - the record page
        finds a building's contracts through that document. The first run wrote one portfolio contract per
        vendor; it becomes the Empire State Building's."""
        self.building_contracts = {}
        for i, b in enumerate(BUILDINGS):
            for code, name, trade, city, accreditation, day_rate in VENDORS:
                first = i == 0
                cid = uid(f"contract:{code}") if first else uid(f"contract:{code}:{b['code']}")
                pid = uid(f"sla:{code}") if first else uid(f"sla:{code}:{b['code']}")
                doc = uid(f"doc:contract:{code}:{b['code']}")
                cname = f"{trade} PPM & reactive - {b['name']}"
                start = date(2025, 7, 1) + timedelta(days=h(cname, 90))
                self.building_contracts[(code, b["code"])] = cid
                await self.insert("documents", {
                    "document_id": doc, "building_id": b["id"], "doc_type": "service_contract", "title": cname,
                    "file_name": f"{b['code']}_{code}_service_contract.pdf",
                    "uploaded_at": datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc), "created_at": NOW,
                }, "(document_id)")
                if not first:
                    await self.insert("vendor_contracts", {
                        "id": cid, "organization_id": ORG_ID, "vendor_id": self.vendor_ids[code], "contract_name": cname,
                        "contract_start": start, "contract_end": start.replace(year=start.year + 3),
                        "contract_value": 180000 + h(cname + "v", 60) * 4000, "status": "active", "country_code": "US",
                        "service_scope": f"{trade} planned and reactive maintenance",
                        "visits_per_year": {"Lifts": 12, "Fire": 4, "Electrical": 4, "Mechanical": 12}[trade],
                        "sla_terms": json.dumps({"p1_response_h": 2, "p2_response_h": 8, "p3_response_h": 48, "p1_complete_h": 8,
                                                 "p2_complete_h": 48, "p3_complete_h": 120, "currency": "USD"}),
                        "created_at": NOW.replace(tzinfo=None),
                    })
                    await self.insert("contract_sla_parameters", {
                        "id": pid, "organization_id": ORG_ID, "vendor_id": self.vendor_ids[code], "contract_id": cid,
                        "contract_ref": cname, "document_id": doc, "status": "draft", "signed_date": start,
                        "sla_response_p1_hours": 2.0, "sla_response_p2_hours": 8.0, "sla_response_p3_hours": 48.0,
                        "sla_response_p4_hours": 120.0, "sla_completion_p1_hours": 8.0, "sla_completion_p2_hours": 48.0,
                        "sla_completion_p3_hours": 120.0, "sla_completion_p4_hours": 336.0, "labour_day_rate": float(day_rate),
                        "labour_hour_rate": round(day_rate / 8, 2), "overtime_rate": round(day_rate / 8 * 1.5, 2),
                        "call_out_rate": 350.0, "payment_terms": "Net 30",
                        "task_criticality_json": json.dumps({"L1": "Life safety / code-required / critical plant failure",
                                                             "L2": "Business critical", "L3": "Routine"}),
                        "created_at": NOW, "updated_at": NOW,
                    })
                elif self.apply:
                    await self.c.execute("UPDATE plenum_cafm.vendor_contracts SET contract_name = $2 WHERE id = $1 AND contract_name <> $2",
                                         cid, cname)
                    await self.c.execute("UPDATE plenum_cafm.contract_sla_parameters SET contract_ref = $2, document_id = $3, "
                                         "updated_at = now() WHERE id = $1 AND document_id IS NULL", pid, cname, doc)
                self.note("contracts per building")
        for w in self.wos:
            cid = self.building_contracts[(w["asset"]["vendor"], w["building"]["code"])]
            if self.apply:
                await self.c.execute("UPDATE plenum_cafm.work_orders SET contract_id = $2 WHERE id = $1 AND contract_id IS DISTINCT FROM $2",
                                     w["id"], cid)

    async def invoices(self) -> None:
        """A quarterly invoice per vendor per building, built from the completed work orders it bills: labour
        at the contract rate, parts fitted, and now and then a line above the contracted rate so the invoice
        check has something to flag."""
        rates = {v[0]: v[5] / 8 for v in VENDORS}
        names = {v[0]: v[1] for v in VENDORS}
        groups: dict[tuple, list] = {}
        for w in self.wos:
            if not w["completed"]:
                continue
            q = (w["completed"].year, (w["completed"].month - 1) // 3 + 1)
            qend = date(q[0] + (q[1] == 4), (q[1] % 4) * 3 + 1, 1)
            if qend > TODAY:
                continue
            groups.setdefault((w["building"]["code"], w["asset"]["vendor"], q), []).append(w)
        for (bcode, vcode, (yr, qn)), wos in sorted(groups.items()):
            b = next(x for x in BUILDINGS if x["code"] == bcode)
            ref = f"INV-{vcode}-{bcode}-{yr}Q{qn}"
            vid_ = uid(f"invoice:{ref}")
            doc = uid(f"doc:invoice:{ref}")
            issued = date(yr + (qn == 4), (qn % 4) * 3 + 1, 10)
            contract_rate = round(rates[vcode], 2)
            lines, matched, flagged, delta_total = [], 0, 0, 0.0
            for n, w in enumerate(sorted(wos, key=lambda x: x["completed"]), 1):
                hours = max(1.0, min(12.0, round((w["hours"] or 2) * 2) / 2))
                over = len(wos) >= 3 and h(f"{ref}:{n}", 7) == 0
                rate = round(contract_rate * 1.25, 2) if over else contract_rate
                parts = round(w["part"][2] * 1.3, 2) if w["part"] else None
                labour = round(hours * rate, 2)
                delta = round((rate - contract_rate) * hours, 2) if over else 0.0
                matched += not over
                flagged += over
                delta_total += delta
                lines.append({
                    "id": uid(f"invoice_line:{ref}:{n}"), "invoice_verification_id": vid_, "organization_id": ORG_ID,
                    "vendor_id": self.vendor_ids[vcode], "invoice_ref": ref, "line_no": n, "line_ref": f"{ref}-{n}",
                    "work_order_id": w["id"], "wo_code": w["code"], "description": w["title"], "labour_hours": hours,
                    "labour_rate": rate, "labour_amount": labour, "part_code": w["part"][1] if w["part"] else None,
                    "parts_qty": 1 if w["part"] else None, "parts_cost": parts, "line_total": round(labour + (parts or 0), 2),
                    "reported_labour_hours": hours, "contract_labour_rate": contract_rate,
                    "match_status": "flagged" if over else "matched", "discrepancy_code": "labour_rate" if over else None,
                    "discrepancy_text": (f"Labour rate ${rate:.2f}/h exceeds contracted ${contract_rate:.2f}/h; about ${delta:.2f}."
                                         if over else None),
                    "delta_gbp": delta if over else None, "adversary_reviewed": False,
                    "raw_metadata": synthetic({"currency": "USD"}), "created_at": NOW, "updated_at": NOW})
            await self.insert("documents", {
                "document_id": doc, "building_id": b["id"], "doc_type": "vendor_invoice", "title": f"{names[vcode]} - {ref}",
                "file_name": f"{ref}.pdf", "uploaded_at": datetime.combine(issued, datetime.min.time(), tzinfo=timezone.utc),
                "created_at": NOW,
            }, "(document_id)")
            await self.insert("invoice_verifications", {
                "id": vid_, "organization_id": ORG_ID, "vendor_id": self.vendor_ids[vcode], "invoice_ref": ref, "document_id": doc,
                "status": "completed", "matched_count": matched, "flagged_count": flagged,
                "matched_flagged_ratio": round(matched / len(lines), 4),
                "lines_json": json.dumps([{"line_id": ln["line_ref"], "wo_code": ln["wo_code"], "status": ln["match_status"],
                                           "delta_gbp": ln["delta_gbp"], "discrepancy": ln["discrepancy_text"],
                                           "pm_actions": ["approve", "challenge", "reject"], "decision": None} for ln in lines]),
                "insights_json": json.dumps({"currency": "USD", "matched_count": matched, "flagged_count": flagged,
                                             "total_flagged_delta_gbp": round(delta_total, 2), "synthetic": True, "seed": SEED}),
                "created_at": datetime.combine(issued, datetime.min.time(), tzinfo=timezone.utc), "updated_at": NOW,
            })
            for ln in lines:
                await self.insert("invoice_lines", ln)

    async def run(self) -> None:
        await self.portfolio()
        await self.vendors()
        await self.assets()
        await self.certificates()
        await self.work()
        await self.energy()
        await self.retitle()
        await self.floors_spaces()
        await self.graph_meters()
        await self.equipment()
        await self.contracts_per_building()
        await self.invoices()


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="hoistra_test")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    c = await asyncpg.connect(dsn_for(args.db), timeout=120)
    print(f"\n################ {args.db} · {ORG_NAME} · two US buildings {'(APPLY)' if args.apply else '(dry run)'} ################")
    if not await c.fetchval("SELECT count(*) FROM plenum_cafm.organizations WHERE id = $1", ORG_ID):
        await c.close()
        raise SystemExit(f"organisation {ORG_ID} not found - this seed adds to an existing company only")
    clash = await c.fetch("SELECT building_code, name FROM plenum_cafm.buildings WHERE organization_id = $1 AND "
                          "(building_code = ANY($2::text[]) OR lower(name) = ANY($3::text[])) AND NOT (building_id = ANY($4::uuid[]))",
                          ORG_ID, [b["code"] for b in BUILDINGS], [b["name"].lower() for b in BUILDINGS], [b["id"] for b in BUILDINGS])
    if clash:
        await c.close()
        raise SystemExit(f"another building already uses these codes or names: {[tuple(r) for r in clash]}")
    s = USSeeder(c, args.apply)
    try:
        if args.apply:
            async with c.transaction():
                await c.execute("SET LOCAL lock_timeout = '10s'")
                await s.run()
        else:
            await s.run()
    finally:
        await c.close()
    print("  rows " + ("written" if args.apply else "that would be written") + " (ON CONFLICT DO NOTHING - existing ids untouched):")
    for k, v in sorted(s.counts.items()):
        print(f"    {k:36} {v:>8,}")
    print("\n  Buildings: " + ", ".join(f"{b['name']} ({b['code']}, {b['id']})" for b in BUILDINGS))
    if args.apply:
        print("  Contract terms are DRAFTS: confirm them on the Vendors page, then Rebuild scorecards.")


if __name__ == "__main__":
    asyncio.run(main())
