"""The document register: types, the personal rule, masking - the rules that hold without a database.

Checked read-only on hoistra_test (2 Oct 2026): Bishopsgate lists 152 documents with how each reached
it; the indexed passport scan is in no register row, so register-scoped search cannot return it."""
from __future__ import annotations

from src.engines import document_register as reg


def test_identity_papers_are_personal_by_type_or_by_flag():
    assert reg.is_personal("visa", None) and reg.is_personal("emirates_id", "standard")
    assert reg.is_personal("staff_list", "personal") and not reg.is_personal("staff_list", None)
    assert not reg.is_personal("vendor_invoice", None) and reg.type_key("vendor_invoice") == "invoice"
    assert {t["key"] for t in reg.doc_types() if t["personal"]} == {"visa", "emirates_id", "passport", "labour_card"}


def test_an_identity_number_shows_only_its_last_four():
    out = reg.mask_numbers("Emirates ID 784-1987-1234567-1, passport N1234567, valid until 2027")
    assert "1234567" not in out and "****4567" in out and "2027" in out


def test_documents_link_to_records_the_register_knows():
    assert set(reg.LINKABLE) >= {"building", "asset", "vendor"}


def test_a_document_doc_rag_is_still_reading_lists_as_indexing(monkeypatch):
    """7 Dec 2026: the dialog offered Index now again while the first copy was still being read,
    and one EICR was indexed four times. The list now says which files doc-rag has in hand."""
    import asyncio
    import uuid

    from src.engines import document_search as ds

    seen: list[str] = []

    async def cols(_session):
        return {("ingestion_documents", "status"), ("ingestion_documents", "uploaded_at")}

    async def grab(_session, sql, params):
        seen.append(sql)
        base = {"title": "EICR", "file_name": "eicr.pdf", "doc_type": "compliance_certificate", "sensitivity": None,
                "added": None, "filed_here": True, "linked_here": False}
        return [dict(base, document_id="d1", chunks=0, indexing=True),
                dict(base, document_id="d2", chunks=12, indexing=True),     # finished: searchable wins
                dict(base, document_id="d3", chunks=0, indexing=False)]

    monkeypatch.setattr(ds, "_columns", cols)
    monkeypatch.setattr(reg, "_grab_rows", grab)
    out = asyncio.run(reg.list_documents(None, building_id=uuid.uuid4(), organization_id=None, building_ids=None,
                                         include_personal=True))
    got = {d["document_id"]: (d["indexed"], d["indexing"]) for d in out["documents"]}
    assert got == {"d1": (False, True), "d2": (True, False), "d3": (False, False)}
    assert "status IN ('pending', 'extracting', 'processing')" in seen[0]
    assert "interval '10 minutes'" in seen[0]


def test_without_the_upload_status_columns_the_list_still_reads(monkeypatch):
    import asyncio
    import uuid

    from src.engines import document_search as ds

    seen: list[str] = []

    async def cols(_session):
        return set()

    async def grab(_session, sql, params):
        seen.append(sql)
        return []

    monkeypatch.setattr(ds, "_columns", cols)
    monkeypatch.setattr(reg, "_grab_rows", grab)
    out = asyncio.run(reg.list_documents(None, building_id=uuid.uuid4(), organization_id=None, building_ids=None,
                                         include_personal=True))
    assert out["ok"] and "FALSE AS indexing" in seen[0] and "iq.status" not in seen[0]
