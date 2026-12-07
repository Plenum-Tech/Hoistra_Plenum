"""Index now sends a file to doc-rag once (7 Dec 2026).

The endpoint's only guard was "the file has no chunks yet", and chunks appear only when doc-rag
finishes, so each press while the first copy was being read sent another: one EICR was indexed
four times. A copy doc-rag still has in hand (pending/extracting/processing, last 10 minutes) now
answers `already_queued` without sending; an older one has stalled and does not hold it back."""
from __future__ import annotations

import asyncio
import inspect

from src.api.routes import documents as routes

SOURCE = inspect.getsource(routes.index_filed_document)


def test_a_file_still_with_doc_rag_is_not_sent_again():
    guard = SOURCE.index("if in_flight:")
    send = SOURCE.index("/doc-rag/documents/upload")
    assert guard < send, "the in-flight check must come before the upload"
    assert '"already_queued": True' in SOURCE


def test_the_check_reads_doc_rags_in_progress_states_within_ten_minutes():
    sql = routes._INDEX_IN_FLIGHT_SQL
    assert "status IN ('pending', 'extracting', 'processing')" in sql
    assert "interval '10 minutes'" in sql
    assert "original_filename = :f" in sql


class _Result:
    def __init__(self, value):
        self._v = value

    def scalar(self):
        return self._v


class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, value=None, boom=False):
        self.value, self.boom, self.params = value, boom, None

    def begin_nested(self):
        return _Nested()

    async def execute(self, _sql, params):
        if self.boom:
            raise RuntimeError("no such column: status")
        self.params = params
        return _Result(self.value)


def test_in_flight_answers_from_the_query():
    s = _Session(True)
    assert asyncio.run(routes._index_in_flight(s, "eicr.pdf")) is True
    assert s.params == {"f": "eicr.pdf"}
    assert asyncio.run(routes._index_in_flight(_Session(False), "eicr.pdf")) is False


def test_the_guard_never_blocks_indexing_on_its_own_error():
    assert asyncio.run(routes._index_in_flight(_Session(boom=True), "eicr.pdf")) is False
    assert asyncio.run(routes._index_in_flight(_Session(True), None)) is False
