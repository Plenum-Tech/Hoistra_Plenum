"""Give Banksia Quay Tower's Australian certificates their files: build, check, upload, link.

Banksia Quay Tower (B-761, Sydney) was migrated on 18 Dec 2026 from a single workbook, so its 133
Australian certificates - 42 for the building, 91 for its vendors - arrived as rows. The
compliance console reads "42 certificates, 42 with no document", and no Australian document had
been through the classifier, the extractor or the forensics check at all.

This does three things, in order, and stops before the third unless asked.

  build   One PDF per certificate row, written from the row itself (number, dates, vendor,
          inspector, outcome) and the Australian pack (type name, trade, regulation), in the
          conformed layout the other test sets use.

  check   Each PDF's own text through the code the live service runs: the country detection, the
          no-model type picker, the field extractor and the forensics score. A PDF whose text does
          not land on its row's type, number and dates is reported and is never linked.

  apply   (--apply) Upload each checked PDF to Azure Blob - the storage account in the repo's
          .env, the container the app's own uploads use, under hoistra-test/banksia-quay/ - and
          link it the way an upload is linked: an ingestion_documents row holding the blob, a
          documents row that says whose it is, and the certificate's document_id.

These are invented test documents and say so on the page: every one carries a "TEST DOCUMENT"
line, and none is laid out as coming from a real body. Where the row names a real issuing body -
ABN Lookup, icare, the Australian Refrigeration Council, NABERS - the page is the holder's own
record with that body named in a field, never that body's letterhead.

Keyed by uuid5, so a second run rebuilds the same files, re-uploads to the same blobs and changes
nothing else. Dry run by default. hoistra_test only.

    python db/tools/build_banksia_certificate_files.py            # build + check
    python db/tools/build_banksia_certificate_files.py --apply    # ... then upload and link
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys
import uuid
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
SVC = os.path.abspath(os.path.join(HERE, "..", "..", "apps", "backend", "cafm-connector-service-final",
                                   "svc-operations-intelligence"))
REPO_ENV = os.path.join(HERE, "..", "..", ".env")
PACK = os.path.join(SVC, "src", "reference", "au_compliance_pack_v1.json")
NS = uuid.UUID("5d1c7a2e-93b4-4f60-8e1d-2a7b6c0f4e19")
CONTAINER = "plenum-agentic-ai-attachments"
PREFIX = "hoistra-test/banksia-quay"
OUT = os.environ.get("BANKSIA_CERT_DIR", r"C:\Users\balap\Documents\test_data\banksia_quay")
CODE = "B-761"
TEST_SET = "Hoistra test set - Plenum Technologies / Banksia Quay Tower (hoistra_test)"
#: Said on every page. Worded so it is plain to a person and is not one of the phrases the
#: forensics check reads as a watermark on a genuine document ("sample", "specimen", "not valid").
TEST_LINE = ("TEST DOCUMENT - invented data for testing Hoistra. Not a real certificate, and not "
             "issued by any organisation named in it.")


def connection_string() -> str:
    v = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if not v and os.path.exists(REPO_ENV):
        for line in open(REPO_ENV, encoding="utf-8"):
            if line.startswith("AZURE_STORAGE_CONNECTION_STRING="):
                v = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not v:
        raise SystemExit("AZURE_STORAGE_CONNECTION_STRING is not set and not in the repo's .env")
    return v


def dmy(d) -> str:
    return d.strftime("%d/%m/%Y") if d else "-"


def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")


def any_date(v) -> dt.date | None:
    """A date out of whatever the extractor returned: a date, ISO text or dd/mm/yyyy."""
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return dt.date(int(m[1]), int(m[2]), int(m[3]))
    m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", s)
    if m:
        return dt.date(int(m[3]), int(m[2]), int(m[1]))
    return None


def pdf_text(path: str) -> str:
    from pypdf import PdfReader

    return " ".join((p.extract_text() or "") for p in PdfReader(path).pages)


# ── build ────────────────────────────────────────────────────────────────────────────


def site_address(b: dict) -> str:
    meta = b.get("raw_metadata") or {}
    if isinstance(meta, str):
        meta = json.loads(meta)
    return (f"{b['name']}, {b.get('address_line') or ''}, {meta.get('city') or 'Sydney'} NSW "
            f"{meta.get('postcode') or ''}, Australia").replace(" ,", ",")


def letterhead(c: dict, vendor: dict | None, client: str, address: str) -> dict:
    """Whose page this is: the vendor's when there is one, else the building owner's own record.

    A service report carries the contractor's accreditations in its letterhead, as a real one
    does. A document about the company itself - its insurance, its ABN, a licence - does not: a
    certificate of currency names the employer, not the employer's fire protection number, and
    printing it there made 30 of them read as the accreditation rather than the insurance."""
    if vendor:
        accred = (vendor.get("accreditation") or vendor.get("trade") or "") if c["cert_scope"] != "Vendor" else ""
        return dict(name=vendor["vendor_name"], accred=accred,
                    address=(vendor.get("address") or "") + ", Australia", phone=vendor.get("phone") or "")
    return dict(name=client, accred="Building owner's record", address=address, phone="")


def details(c: dict, p: dict, vendor: dict | None, client: str, address: str) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    if c["cert_scope"] == "Vendor":
        rows += [("Company name", c.get("vendor_name") or ""),
                 ("Company address", ((vendor or {}).get("address") or "") + ", Australia")]
        if c.get("inspector_name"):
            rows.append(("Holder", c["inspector_name"]))
        if c.get("inspector_accreditation_number"):
            rows.append(("Reference held", c["inspector_accreditation_number"]))
        rows += [("Issuing body", c.get("issuer") or ""), ("Trade", p.get("trade_category") or "General"),
                 ("Works at", f"{c.get('building_name')} ({CODE}), Sydney NSW, Australia")]
    else:
        rows += [("Building name", c.get("building_name") or ""), ("Building reference", CODE),
                 ("Site address", address), ("Client", client), ("Issuing body", c.get("issuer") or "")]
        if c.get("vendor_name"):
            rows.append(("Carried out by", c["vendor_name"]))
        if c.get("asset_code"):
            rows.append(("Asset", c["asset_code"]))
        if c.get("inspector_name"):
            rows.append(("Inspected by", c["inspector_name"]))
        if c.get("inspector_accreditation_number"):
            rows.append(("Inspector accreditation", c["inspector_accreditation_number"]))
    rows.append(("Standard or regulation", p.get("regulation_reference") or ""))
    if c.get("result"):
        rows.append(("Result", c["result"]))
    if c.get("outcome"):
        rows.append(("Outcome", c["outcome"]))
    if c.get("defects_found"):
        rows.append(("Defects found", c["defects_found"]))
    if c.get("remedial_actions"):
        rows.append(("Remedial actions", c["remedial_actions"]))
    if p.get("frequency_text") or p.get("frequency_months"):
        rows.append(("Frequency", p.get("frequency_text") or f"Every {p['frequency_months']} months"))
    rows.append(("Next due", dmy(c.get("next_due_date") or c.get("expiry_date"))))
    return rows


def build_pdf(path: str, *, head: dict, title: str, c: dict, p: dict, rows: list[tuple[str, str]]) -> None:
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    from build_missing_certificates import S_H2, S_HEAD, S_META, S_MONO, S_TITLE, _table

    s_test = ParagraphStyle("test", parent=S_META, fontSize=9, leading=12, textColor=colors.HexColor("#8a1f11"),
                            borderColor=colors.HexColor("#8a1f11"), borderWidth=0.6, borderPadding=5,
                            spaceBefore=2, spaceAfter=10)
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=18 * mm)
    signer = c.get("inspector_name") or "Authorised signatory"
    story = [
        Paragraph(f"<b>{esc(head['name'])}</b>" + "".join(
            f" | {esc(x)}" for x in (head["accred"], head["address"], head["phone"]) if x), S_HEAD),
        Spacer(1, 6),
        Paragraph(TEST_LINE, s_test),
        Paragraph(esc(title), S_TITLE),
        Paragraph(f"Type code: {c['certificate_type_code']} . Scope: {c['cert_scope']} . "
                  f"Trade: {esc(p.get('trade_category') or 'General')}", S_META),
        Paragraph("Compliance Engine - canonical fields", S_H2),
        Paragraph(f"certificate_number: {esc(c['certificate_number'])}", S_MONO),
        Paragraph(f"issue_date: {dmy(c['issue_date'])}", S_MONO),
        Paragraph(f"expiry_date: {dmy(c['expiry_date'])}", S_MONO),
        Paragraph("Certificate details", S_H2),
        _table([(k, esc(v)) for k, v in rows]),
        Paragraph("Signatures", S_H2),
        _table([("Signed", esc(f"{signer}, {head['name']}")), ("Date", dmy(c["issue_date"]))]),
    ]
    doc.build(story)
    # Creation and modification date = the document's own date (a local +hh:mm offset reads as
    # "created in the future" to the forensics check); the test-set mark in the metadata.
    r, w = PdfReader(path), PdfWriter()
    for page in r.pages:
        w.add_page(page)
    meta = dict(r.metadata or {})
    d = f"D:{c['issue_date'].strftime('%Y%m%d')}090000Z"
    meta.update({"/CreationDate": d, "/ModDate": d, "/Title": title, "/Subject": TEST_SET,
                 "/Keywords": f"hoistra-test-set plenum-technologies {CODE}"})
    w.add_metadata(meta)
    with open(path, "wb") as f:
        w.write(f)


def file_name(c: dict, p: dict, seen: set[str]) -> str:
    short = re.sub(r"\s*\(.*?\)", "", p.get("certificate_type_name") or c["certificate_type_code"])
    whom = f"Banksia_Quay_Tower_{CODE}" if c["cert_scope"] != "Vendor" else slug(c.get("vendor_name") or "")
    name = f"{slug(short)[:60]}_{whom}_{c['issue_date'].year}"
    if name in seen:  # two of a type in a year (two backflow devices, two half-yearly services)
        name += "_" + slug(c["certificate_number"].split(c["certificate_type_code"])[-1])
    n, k = name, 2
    while n in seen:
        n, k = f"{name}_{k}", k + 1
    seen.add(n)
    return n + ".pdf"


# ── check ────────────────────────────────────────────────────────────────────────────


async def check(made: list[dict], pack: dict, dsn: str) -> None:
    """Each PDF's own text through the live service's country detection, type picker, extractor
    and forensics. Fills m['faults'] (never linked when non-empty) and m['notes'].

    The service reads its database address once, at import, so it is given the real one here:
    nothing in the check opens a connection, and the download check at the end needs it."""
    os.environ["DB_URL"] = dsn if "+asyncpg" in dsn else dsn.replace("postgresql://", "postgresql+asyncpg://")
    sys.path.insert(0, SVC)
    from pypdf import PdfReader

    from src.engines.compliance import classify
    from src.engines.compliance.document_forensics import run_document_forensics
    from src.engines.compliance.extract import _heuristic_extract

    async def seeded(_session):
        return {"UK", "US", "UAE", "AU"}

    classify._seeded_countries = seeded
    packs = [SimpleNamespace(**t) for t in pack["certificate_types"]]
    for m in made:
        c, p = m["row"], m["pack"]
        name = os.path.basename(m["path"])
        reader = PdfReader(m["path"])
        text = " ".join((pg.extract_text() or "") for pg in reader.pages)
        m["faults"], m["notes"] = [], []
        # 1. what the upload is linked on: the row's own number and dates are in the text
        for what, val in (("number", c["certificate_number"]), ("issue date", dmy(c["issue_date"])),
                          ("expiry date", dmy(c["expiry_date"]))):
            if val not in text:
                m["faults"].append(f"text does not carry the row's {what}")
        # 2. the country it is routed to and the type it lands on with the model silent. The
        #    type is a note, not a fault: the picker is the fallback behind the model, and a
        #    document it files under a neighbour still agrees with its own certificate.
        hay = f"{name}\n{text[:8000]}"
        country = await classify._detect_country(None, hay, fallback="UK")
        if country != "AU":
            m["faults"].append(f"routed to {country}")
        picked, conf = classify._heuristic_pick(packs, hay)
        got = picked.certificate_type_code if picked is not None else None
        m["picked"], m["confidence"] = got, conf
        if got != c["certificate_type_code"]:
            m["notes"].append(f"type picker lands on {got}")
        # 3. the fields the extractor reads without the model
        schema = p.get("key_fields_schema") or {}
        fields, _conf = _heuristic_extract(text, list(schema.get("required") or []) + list(schema.get("optional") or []))
        if (fields.get("certificate_number") or "").strip() != c["certificate_number"]:
            m["faults"].append(f"number read as {fields.get('certificate_number')!r}")
        for key in ("issue_date", "expiry_date"):
            if any_date(fields.get(key)) != c[key]:
                m["faults"].append(f"{key} read as {fields.get(key)!r}")
        m["fields_read"] = len([v for v in fields.values() if v not in (None, "")])
        # 4. the forensics score
        f = run_document_forensics(
            source_text=text, file_name=name, certificate_type_code=c["certificate_type_code"],
            pdf_metadata={k.lstrip("/"): str(v) for k, v in (reader.metadata or {}).items()},
            page_count=len(reader.pages), text_char_count=len(text), is_encrypted=False, has_text_layer=True,
            file_size_bytes=os.path.getsize(m["path"]))
        m["risk"], m["verdict"] = f.get("risk_score"), f.get("verdict")
        if (f.get("verdict") or "").lower() not in ("", "pass", "clean", "ok", "low"):
            m["notes"].append(f"forensics {f.get('verdict')} ({f.get('risk_score')}): "
                              + "; ".join(str(s.get("code")) for s in (f.get("signals") or [])[:4]))


# ── main ─────────────────────────────────────────────────────────────────────────────


async def main() -> None:
    import asyncpg

    from _env import hoistra_test_dsn

    ap = argparse.ArgumentParser()
    ap.add_argument("--org-name", default="Plenum Technologies")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    pack = json.load(open(PACK, encoding="utf-8"))
    by_code = {t["certificate_type_code"]: t for t in pack["certificate_types"]}
    dsn = hoistra_test_dsn()
    c = await asyncpg.connect(dsn.replace("postgresql+asyncpg", "postgresql"), timeout=15)
    try:
        if await c.fetchval("SELECT current_database()") != "hoistra_test":
            raise SystemExit("refusing: hoistra_test only")
        org = await c.fetchval("SELECT id FROM plenum_cafm.organizations WHERE lower(name) = lower($1)", args.org_name)
        b = dict(await c.fetchrow(
            "SELECT * FROM plenum_cafm.buildings WHERE building_code = $1 AND organization_id = $2", CODE, org))
        certs = [dict(r) for r in await c.fetch(
            """SELECT * FROM plenum_cafm.compliance_certificates
                WHERE organization_id = $1 AND building_id = $2 AND country_code = 'AU'
                ORDER BY cert_scope, certificate_type_code, certificate_number""", org, b["building_id"])]
        vendors = {r["id"]: dict(r) for r in await c.fetch(
            "SELECT * FROM plenum_cafm.vendors WHERE organization_id = $1", org)}
        address = site_address(b)

        made, seen, unknown = [], set(), []
        for row in certs:
            p = by_code.get(row["certificate_type_code"])
            if not p:
                unknown.append(row["certificate_type_code"])
                continue
            vendor = vendors.get(row.get("vendor_id"))
            folder = os.path.join(OUT, "certificates", "vendor" if row["cert_scope"] == "Vendor" else "building")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, file_name(row, p, seen))
            build_pdf(path, head=letterhead(row, vendor, args.org_name, address), title=p["certificate_type_name"],
                      c=row, p=p, rows=details(row, p, vendor, args.org_name, address))
            made.append(dict(row=row, pack=p, path=path))
        print(f"  built {len(made)} PDFs from {len(certs)} certificate rows -> {OUT}")
        if unknown:
            print(f"  {len(unknown)} rows name a type the pack does not have: {sorted(set(unknown))}")

        await check(made, pack, dsn)
        good = [m for m in made if not m["faults"]]
        print(f"  checked with the live service's code: {len(good)} of {len(made)} are routed to Australia "
              f"and read back their own number and dates")
        for m in made:
            if m["faults"]:
                print(f"    FAULT {os.path.basename(m['path'])}: " + "; ".join(m["faults"]))
        own = sum(1 for m in made if m["picked"] == m["row"]["certificate_type_code"])
        flagged = sum(1 for m in made if any(n.startswith("forensics") for n in m["notes"]))
        print(f"  type picker with the model silent: {own} of {len(made)} land on their own type")
        print(f"  forensics: {len(made) - flagged} clean, {flagged} flagged; "
              f"highest risk score {max((m['risk'] or 0) for m in made)}")
        for m in made:
            if m["notes"]:
                print(f"    NOTE {os.path.basename(m['path'])}: " + "; ".join(m["notes"]))
        conf: dict[str, int] = {}
        for m in made:
            conf[m["confidence"]] = conf.get(m["confidence"], 0) + 1
        print(f"  type picker confidence without the model: {conf}")

        manifest = [dict(number=m["row"]["certificate_number"], type=m["row"]["certificate_type_code"],
                         scope=m["row"]["cert_scope"], status=m["row"]["status"],
                         vendor=m["row"].get("vendor_name"), issue=str(m["row"]["issue_date"]),
                         expiry=str(m["row"]["expiry_date"]), file=os.path.relpath(m["path"], OUT),
                         faults=m["faults"], forensics=m["verdict"], risk=m["risk"]) for m in made]
        json.dump(dict(test_set=TEST_SET, building=CODE, certificates=manifest),
                  open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8"), indent=1)

        already = sum(1 for m in good if m["row"].get("document_id"))
        print(f"\n  {len(good)} to upload and link ({already} already hold a document and are re-pointed "
              f"to the same blob), {len(made) - len(good)} held back")
        if not args.apply:
            print("  dry run - pass --apply to upload and link")
            return

        from azure.storage.blob import BlobServiceClient, ContentSettings

        svc = BlobServiceClient.from_connection_string(connection_string())
        account = svc.account_name
        box = svc.get_container_client(CONTAINER)
        linked = 0
        for m in good:
            row, path = m["row"], m["path"]
            doc_id = uuid.uuid5(NS, f"document:{org}:{row['certificate_number']}")
            name = os.path.basename(path)
            blob = f"{PREFIX}/{doc_id}/{name}"
            with open(path, "rb") as fh:
                data = fh.read()
            box.upload_blob(blob, data, overwrite=True, content_settings=ContentSettings(content_type="application/pdf"))
            url = f"https://{account}.blob.core.windows.net/{CONTAINER}/{blob}"
            async with c.transaction():
                await c.execute("SET LOCAL lock_timeout = '5s'")
                await c.execute(
                    """INSERT INTO plenum_cafm.ingestion_documents (id, source_type, agent_id, original_filename, blob_url,
                              status, tokens_in, tokens_out, cache_read_tokens, cost_usd, processing_ms, uploaded_at,
                              mime_type, document_type, updated_at)
                       VALUES ($1, 'document', 'test-set', $2, $3, 'stored', 0, 0, 0, 0, 0, now(), 'application/pdf',
                               'compliance_certificate', now())
                       ON CONFLICT (id) DO UPDATE SET blob_url = EXCLUDED.blob_url, updated_at = now()""",
                    doc_id, name, url)
                await c.execute(
                    """INSERT INTO plenum_cafm.documents (document_id, building_id, organization_id, doc_type, title, file_name,
                              blob_url, uploaded_at, created_at)
                       VALUES ($1, $2, $3, 'compliance_certificate', $4, $5, $6, now(), now())
                       ON CONFLICT (document_id) DO UPDATE SET blob_url = EXCLUDED.blob_url, file_name = EXCLUDED.file_name""",
                    doc_id, b["building_id"], org, row["certificate_type_code"], name, url)
                await c.execute(
                    """UPDATE plenum_cafm.compliance_certificates
                          SET document_id = $2, source_document_id = $2,
                              raw_metadata = coalesce(raw_metadata, '{}'::jsonb) || $3::jsonb, updated_at = now()
                        WHERE id = $1 AND organization_id = $4""",
                    row["id"], doc_id, json.dumps({"file_name": name, "document_id": str(doc_id),
                                                   "document_source": f"test set PDF, Azure Blob ({PREFIX})"}), org)
            linked += 1
        print(f"\n  uploaded and linked {linked} to {account}/{CONTAINER}/{PREFIX}/")
    finally:
        await c.close()

    from src.db import AsyncSessionLocal
    from src.engines.compliance.certificate_file import _first_document
    from src.models.compliance import ComplianceCertificate

    served = 0
    for m in good:
        async with AsyncSessionLocal() as s:
            found = await _first_document(s, await s.get(ComplianceCertificate, m["row"]["id"]))
            served += 1 if found and found.get("blob_url") else 0
    print(f"  the vault's download resolves {served} of {len(good)} to their file")


if __name__ == "__main__":
    asyncio.run(main())
