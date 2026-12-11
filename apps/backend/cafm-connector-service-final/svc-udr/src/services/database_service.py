"""
Core CRUD engine for the Universal Database Reader.

All table/column identifiers are validated against a strict regex and then
confirmed to exist in information_schema before any SQL runs — same pattern
as cafm-connector-service/table_customizer.py but extended with search and
agent-friendly responses.
"""
import re
from decimal import Decimal
from datetime import datetime, date, time
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from ..config import settings
from ..core.exceptions import (
    UDRError,
    UnsafeIdentifierError,
    TableNotFoundError,
    ColumnNotFoundError,
    RecordNotFoundError,
    UnsafeQueryError,
)
from ..core.logging import get_logger
from . import scope
from .principal import Principal

log = get_logger(__name__)

# Same guard used by table_customizer.py — never relax this.
_SAFE_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")

#: Set once the scoped views have been seen. Never cached as False — see _scoped_views_exist.
_SCOPED_VIEWS_PRESENT = False

SCHEMA = settings.db_schema


# ── a vendor's lifecycle is not a generic write ───────────────────────────────
#
# Deleting a vendor is done in one place (Hussain, 12 Oct 2026): the Vendors page, through
# operations-intelligence, which runs a dry run, asks for the name typed back, clears the
# vendor's current assignments and writes the vendor audit trail. A vendor with history is
# RETIRED, not removed — the row stays with status 'deleted' and " (deleted)" on its name, so
# the work and invoices that name it still resolve. Every write this service makes — the REST
# routes, this service's agent tools, and the chat agent's proxies to both — goes through
# DatabaseService, so the vendors table is guarded here, once: no delete, no status change,
# and no edit at all to a retired vendor's row. No caller is exempt; a superadmin's delete
# needs its trail entry as much as anyone's.

_VENDORS = "vendors"
#: vendors.status of a retired vendor.
_DELETED = "deleted"

_USE_VENDOR_DELETE = ("Vendors are deleted from the Vendors page, where the delete is checked "
                      "and recorded in the vendor audit trail.")


class WriteRefused(UDRError):
    """A write this service will not make. Carries the HTTP status and reason for the routes;
    its message is what the agent tools relay as is."""

    def __init__(self, status_code: int, reason: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.reason = reason


class VendorWriteRefused(WriteRefused):
    """A vendor write that only the vendor delete may make, or that links new data to a
    retired vendor."""


class ReadRefused(WriteRefused):
    """A read this service will not make for this caller. A WriteRefused by type so the routes
    answer it with its own status and reason, the same way."""


#: What a consultant is told for a table that nothing can narrow to their buildings.
_NOT_SCOPED_FOR_READER = (
    "That table is not building data that can be narrowed to the buildings you hold, so it is "
    "not read for this account. Read the building records it relates to instead."
)


def _vendor_status(value: Any) -> str:
    # NULL is live and case is ignored: the same test as operations-intelligence's
    # live_vendor_sql (shared/vendor_identity.py), the source of truth.
    return "active" if value is None else str(value).lower()


#: Columns that name a vendor, in whichever table carries them (12 Oct 2026). A value written
#: into one links new work, a contact or a contract to that vendor, which the spec refuses for
#: a retired vendor on every path.
_VENDOR_REF_COLUMNS = frozenset({"vendor_id", "assigned_vendor", "supplier_id", "contractor_id"})

#: A vendors read filtered on one of these is an exact lookup — resolving the vendor a closed
#: work order names — so it is history and keeps retired rows (12 Oct 2026).
_VENDOR_KEY_COLUMNS = frozenset({"id", "vendor_code"})

#: The live-vendor test on the unaliased vendors table; operations-intelligence's
#: live_vendor_sql (shared/vendor_identity.py) is the source of truth. to_jsonb so a
#: deployment without the column reads every row as live rather than failing.
_LIVE_VENDOR_SQL = f"COALESCE(lower(to_jsonb(\"{_VENDORS}\")->>'status'), 'active') <> '{_DELETED}'"

#: Append-only records written by the actions they describe (12 Oct 2026). The vendor audit
#: trail is read from ops_audit_log and trusts what a row says, so a row inserted through
#: generic CRUD would be a "deleted" entry nobody made. Reads stay open.
_AUDIT_TABLES = frozenset({"ops_audit_log", "audit_logs"})


def _refuse_audit_write(table: str) -> None:
    if table.strip().lower() in _AUDIT_TABLES:
        log.warning("db.write.audit_table_refused", table=table)
        raise WriteRefused(
            403, "audit_trail_read_only",
            "The audit trail cannot be edited here. Its entries are written by the actions "
            "they record.",
        )


def _live_vendors_only(table: str, filters: dict[str, Any] | None = None) -> bool:
    """Whether a vendors read leaves out retired vendors: a list read does; a read that asks
    about status, or looks one vendor up exactly, is a history read and does not."""
    if table != _VENDORS:
        return False
    keys = {str(k).lower() for k in (filters or {})}
    return "status" not in keys and not (keys & _VENDOR_KEY_COLUMNS)


def _assert_not_denied(table: str) -> None:
    """Refuse a table that is closed to this service outright.

    Called from _validate_ident so it covers every route at once — read, search, get, create,
    update and delete all pass a table name through there, and a guard added per method is a
    guard the next method forgets."""
    if scope.is_denied(table):
        log.warning("db.security.denied_table", table=table)
        raise UnsafeQueryError(
            f"The table {table!r} is not available through the Universal Database Reader."
        )


def _validate_ident(name: str) -> str:
    if not _SAFE_IDENT.match(name):
        log.warning(
            "db.security.unsafe_identifier",
            identifier=name,
            reason="failed _SAFE_IDENT regex — rejected before any DB call",
        )
        raise UnsafeIdentifierError(f"Unsafe identifier rejected: {name!r}")
    return name


def _serialize(value: Any) -> Any:
    """Convert non-JSON-serializable DB types to safe primitives."""
    if isinstance(value, (UUID, datetime, date, time)):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _serialize_row(row: dict) -> dict:
    return {k: _serialize(v) for k, v in row.items()}


#: An ISO date, or an ISO timestamp with an optional zone (11 Dec 2026, coerce_date_params).
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$")


def unique_column_names(keys: list[Any]) -> list[str]:
    """Result column names with every repeat numbered: sum, sum_2, sum_3 (11 Dec 2026).

    A caller's SELECT often has two unnamed aggregates - `sum(budget_amount), sum(actual_amount)` -
    and Postgres names both "sum". The row was built as a dict keyed by name, so the second value
    overwrote the first and the chat answered budget-against-actual with the actuals only."""
    taken = {str(k) for k in keys}
    seen: dict[str, int] = {}
    out: list[str] = []
    for k in keys:
        name = str(k)
        if name in seen:
            n = seen[name]
            while True:
                n += 1
                candidate = f"{name}_{n}"
                if candidate not in taken:
                    break
            seen[name] = n
            taken.add(candidate)
            name = candidate
        else:
            seen[name] = 1
        out.append(name)
    return out


def coerce_date_params(params: dict[str, Any] | None) -> dict[str, Any]:
    """Parameters with every ISO date string as a date and every ISO timestamp as a datetime.

    A caller's parameters arrive as JSON, so a date is text. asyncpg will not bind text to a date
    column ("'str' object has no attribute 'toordinal'"), and `l.end_date >= :start` with
    start='2026-12-01' failed with a 500 (11 Dec 2026). Anything else is left exactly as sent."""
    out: dict[str, Any] = {}
    for key, value in (params or {}).items():
        if isinstance(value, str) and _ISO_DATE.match(value):
            try:
                out[key] = date.fromisoformat(value)
                continue
            except ValueError:
                pass
        if isinstance(value, str) and _ISO_TIMESTAMP.match(value):
            try:
                out[key] = datetime.fromisoformat(value.replace("Z", "+00:00").replace(" ", "T", 1))
                continue
            except ValueError:
                pass
        out[key] = value
    return out


class DatabaseService:
    """Reads and writes any table in the schema, restricted to what ``principal`` may see.

    ``principal`` is optional so internal callers (migrations, tests) keep working unchanged;
    every HTTP route passes a real one. See services/scope.py for what "restricted" means per
    table — the predicate is derived from the table's own columns at request time, because the
    table is not known until the request arrives.
    """

    def __init__(self, session: AsyncSession, principal: "Principal | None" = None) -> None:
        self._db = session
        self._principal = principal

    async def _scope(self, table: str) -> tuple[str, dict[str, Any]]:
        """The row restriction for this caller on this table: ``(fragment, params)``.

        A caller who is not an administrator (a consultant, 24 Nov 2026) is refused a table
        with neither a company nor a building column: no predicate can narrow it, so reading it
        would read every company's rows. An administrator reads it as before."""
        columns = await scope.scope_columns(self._db, table)
        principal = self._principal
        if principal is not None and not principal.is_admin and (
                scope.admin_only(table) or not (columns & {scope.ORG_COLUMN, scope.BUILDING_COLUMN})):
            log.warning("db.read.not_scoped_for_reader", table=table)
            raise ReadRefused(403, "not_scoped_for_reader", _NOT_SCOPED_FOR_READER)
        return scope.predicate_for(columns, principal, table=table)

    async def _scoped_views_exist(self) -> bool:
        """Whether the filtered views are in place. Checked once per process, and only ever
        cached as True — a False must be re-checked, because the migration may land at any
        moment and a cached False would keep the route refusing for the life of the process."""
        global _SCOPED_VIEWS_PRESENT
        if _SCOPED_VIEWS_PRESENT:
            return True
        found = bool(
            await self._db.scalar(
                text(
                    "SELECT 1 FROM information_schema.schemata "
                    "WHERE schema_name = :schema LIMIT 1"
                ),
                {"schema": scope.SCOPED_SCHEMA},
            )
        )
        _SCOPED_VIEWS_PRESENT = found
        return found

    async def _scoped_insert_values(self, table: str, data: dict[str, Any]) -> dict[str, Any]:
        """``data`` with the caller's company stamped on, or an error if they named another.

        Unrestricted callers (superadmin, internal) are passed through untouched, so seeds and
        migrations that legitimately write across companies keep working.
        """
        principal = self._principal
        if principal is None or principal.unrestricted:
            return data
        columns = await scope.scope_columns(self._db, table)
        if scope.ORG_COLUMN not in columns:
            return data
        if principal.organization_id is None:
            raise UnsafeQueryError(
                "Your account is not attached to a company, so it cannot create records here."
            )
        given = data.get(scope.ORG_COLUMN)
        if given is not None and str(given) != str(principal.organization_id):
            raise UnsafeQueryError(
                "You can only create records within your own company."
            )
        return {**data, scope.ORG_COLUMN: str(principal.organization_id)}

    # ── Schema introspection ──────────────────────────────────────────────────

    async def list_tables(self) -> list[dict]:
        """Return all base tables in the schema with live row estimates."""
        log.debug("db.list_tables.start", schema=SCHEMA)
        result = await self._db.execute(
            text("""
                SELECT t.table_name,
                       COALESCE(s.n_live_tup, 0) AS row_estimate
                FROM information_schema.tables t
                LEFT JOIN pg_stat_user_tables s
                    ON s.relname = t.table_name
                    AND s.schemaname = t.table_schema
                WHERE t.table_schema = :schema
                  AND t.table_type = 'BASE TABLE'
                ORDER BY t.table_name
            """),
            {"schema": SCHEMA},
        )
        # Denied tables are not listed either. Leaving them in the catalogue only invites the
        # agent to name one and be refused, and the refusal itself confirms the table exists.
        tables = [
            {"table": r.table_name, "row_estimate": int(r.row_estimate)}
            for r in result
            if not scope.is_denied(r.table_name)
        ]
        log.info("db.list_tables.done", schema=SCHEMA, table_count=len(tables))
        return tables

    async def describe_table(self, table: str) -> dict:
        """Return columns, primary keys, and foreign keys for a table."""
        log.debug("db.describe_table.start", table=table, schema=SCHEMA)
        _validate_ident(table)
        await self._assert_table_exists(table)

        cols_result = await self._db.execute(
            text("""
                SELECT column_name,
                       data_type,
                       is_nullable,
                       column_default,
                       character_maximum_length,
                       numeric_precision,
                       numeric_scale
                FROM information_schema.columns
                WHERE table_schema = :schema
                  AND table_name   = :table
                ORDER BY ordinal_position
            """),
            {"schema": SCHEMA, "table": table},
        )
        columns = [
            {
                "name": c.column_name,
                "type": c.data_type,
                "nullable": c.is_nullable == "YES",
                "default": c.column_default,
                "max_length": c.character_maximum_length,
                "numeric_precision": c.numeric_precision,
                "numeric_scale": c.numeric_scale,
            }
            for c in cols_result
        ]

        pk_result = await self._db.execute(
            text("""
                SELECT kcu.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                    ON tc.constraint_name = kcu.constraint_name
                    AND tc.table_schema   = kcu.table_schema
                WHERE tc.constraint_type = 'PRIMARY KEY'
                  AND tc.table_schema    = :schema
                  AND tc.table_name      = :table
                ORDER BY kcu.ordinal_position
            """),
            {"schema": SCHEMA, "table": table},
        )
        primary_keys = [r.column_name for r in pk_result]

        fk_result = await self._db.execute(
            text("""
                SELECT kcu.column_name,
                       ccu.table_name  AS references_table,
                       ccu.column_name AS references_column
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                    ON tc.constraint_name = kcu.constraint_name
                    AND tc.table_schema   = kcu.table_schema
                JOIN information_schema.constraint_column_usage ccu
                    ON ccu.constraint_name = tc.constraint_name
                WHERE tc.constraint_type = 'FOREIGN KEY'
                  AND tc.table_schema    = :schema
                  AND tc.table_name      = :table
            """),
            {"schema": SCHEMA, "table": table},
        )
        foreign_keys = [
            {
                "column": r.column_name,
                "references_table": r.references_table,
                "references_column": r.references_column,
            }
            for r in fk_result
        ]

        log.info(
            "db.describe_table.done",
            table=table,
            column_count=len(columns),
            pk_count=len(primary_keys),
            fk_count=len(foreign_keys),
        )
        return {
            "table": table,
            "schema": SCHEMA,
            "columns": columns,
            "primary_keys": primary_keys,
            "foreign_keys": foreign_keys,
        }

    # ── Read operations ───────────────────────────────────────────────────────

    async def read_records(
        self,
        table: str,
        filters: dict[str, Any] | None = None,
        columns: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
        order_by: str | None = None,
        order_dir: str = "asc",
    ) -> dict:
        log.debug(
            "db.read_records.start",
            table=table,
            filters=list(filters.keys()) if filters else None,
            columns=columns,
            limit=limit,
            offset=offset,
            order_by=order_by,
            order_dir=order_dir,
        )
        _validate_ident(table)
        await self._assert_table_exists(table)
        limit = min(max(1, limit), settings.max_query_rows)
        offset = max(0, offset)

        col_list = "*"
        if columns:
            for c in columns:
                _validate_ident(c)
            col_list = ", ".join(f'"{c}"' for c in columns)

        where_clause = ""
        filter_params: dict[str, Any] = {}
        if filters:
            parts = []
            for i, (col, val) in enumerate(filters.items()):
                _validate_ident(col)
                key = f"f{i}"
                parts.append(f'"{col}" = :{key}')
                filter_params[key] = val
            where_clause = "WHERE " + " AND ".join(parts)

        # The caller's own restriction, derived from this table's columns. Applied to the row
        # query AND the count — a total that counts rows the caller cannot read is a worse lie
        # than showing none, because it drives "has_more" and the pager.
        scope_sql, scope_params = await self._scope(table)
        where_clause = scope.combine(where_clause, scope_sql)
        filter_params.update(scope_params)
        # A retired vendor is history, not a supplier one can pick (12 Oct 2026); the total is
        # narrowed with the rows.
        if _live_vendors_only(table, filters):
            where_clause = scope.combine(where_clause, _LIVE_VENDOR_SQL)

        order_clause = ""
        if order_by:
            _validate_ident(order_by)
            direction = "DESC" if order_dir.lower() == "desc" else "ASC"
            order_clause = f'ORDER BY "{order_by}" {direction}'

        rows_sql = f"""
            SELECT {col_list}
            FROM {SCHEMA}."{table}"
            {where_clause}
            {order_clause}
            LIMIT :limit OFFSET :offset
        """
        rows_result = await self._db.execute(
            text(rows_sql),
            {**filter_params, "limit": limit, "offset": offset},
        )
        rows = [_serialize_row(dict(r._mapping)) for r in rows_result]

        count_sql = f'SELECT COUNT(*) FROM {SCHEMA}."{table}" {where_clause}'
        total = (await self._db.execute(text(count_sql), filter_params)).scalar() or 0

        log.info(
            "db.read_records.done",
            table=table,
            rows_returned=len(rows),
            total=int(total),
            has_more=(offset + len(rows)) < int(total),
            offset=offset,
            limit=limit,
        )
        return {
            "table": table,
            "rows": rows,
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "has_more": (offset + len(rows)) < int(total),
        }

    async def get_record(
        self,
        table: str,
        record_id: Any,
        id_column: str = "id",
    ) -> dict:
        log.debug("db.get_record.start", table=table, record_id=record_id, id_column=id_column)
        _validate_ident(table)
        _validate_ident(id_column)
        await self._assert_table_exists(table)

        scope_sql, scope_params = await self._scope(table)
        where = scope.combine(f'WHERE "{id_column}" = :rid', scope_sql)
        # By id or code it is a history lookup and finds a retired vendor; by anything else
        # (a name) it is picking one, and does not (12 Oct 2026).
        if _live_vendors_only(table, {id_column: record_id}):
            where = scope.combine(where, _LIVE_VENDOR_SQL)
        result = await self._db.execute(
            text(f'SELECT * FROM {SCHEMA}."{table}" {where}'),
            {"rid": record_id, **scope_params},
        )
        row = result.fetchone()
        if row is None:
            log.warning(
                "db.get_record.not_found",
                table=table,
                id_column=id_column,
                record_id=record_id,
            )
            raise RecordNotFoundError(
                f"No record found in {table} where {id_column} = {record_id!r}"
            )
        log.info("db.get_record.found", table=table, id_column=id_column, record_id=record_id)
        return _serialize_row(dict(row._mapping))

    async def search_records(
        self,
        table: str,
        search_term: str,
        search_columns: list[str],
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        log.debug(
            "db.search_records.start",
            table=table,
            search_term=search_term[:80],
            search_columns=search_columns,
            limit=limit,
            offset=offset,
        )
        _validate_ident(table)
        await self._assert_table_exists(table)
        for col in search_columns:
            _validate_ident(col)
        limit = min(max(1, limit), settings.max_query_rows)

        # Parenthesised before anything is ANDed to it. The search terms are ORed, and OR binds
        # looser than AND — `a ILIKE t OR b ILIKE t AND scope` would apply the scope to the last
        # term only and return every row matching the first, which is the leak this fixes.
        like_parts = " OR ".join(f'"{c}"::text ILIKE :term' for c in search_columns)
        scope_sql, scope_params = await self._scope(table)
        where = scope.combine(f"WHERE ({like_parts})", scope_sql)
        # A search is how the agent finds a vendor to act on; a retired one is not a candidate
        # (12 Oct 2026). History is read by id or with a status filter through read_records.
        if _live_vendors_only(table):
            where = scope.combine(where, _LIVE_VENDOR_SQL)
        sql = f"""
            SELECT * FROM {SCHEMA}."{table}"
            {where}
            LIMIT :limit OFFSET :offset
        """
        result = await self._db.execute(
            text(sql),
            {"term": f"%{search_term}%", "limit": limit, "offset": offset, **scope_params},
        )
        rows = [_serialize_row(dict(r._mapping)) for r in result]
        log.info(
            "db.search_records.done",
            table=table,
            search_term=search_term[:80],
            search_columns=search_columns,
            results=len(rows),
        )
        return {
            "table": table,
            "search_term": search_term,
            "rows": rows,
            "count": len(rows),
            "limit": limit,
            "offset": offset,
        }

    async def execute_select(
        self,
        sql: str,
        params: dict[str, Any] | None = None,
    ) -> list[dict]:
        """Run a caller-supplied SELECT (or WITH ... SELECT) query, in a read-only transaction.

        25 Nov 2026: the prefix check alone refused every `WITH` the orchestrator's database agent
        wrote, and was the only thing between this route and a write (a WITH can carry a DELETE,
        a SELECT can call a function that writes). The transaction is now READ ONLY before the
        caller's SQL runs, so Postgres itself refuses any write; WITH is accepted.
        """
        stripped = sql.strip()
        if not stripped.upper().startswith(("SELECT", "WITH")):
            log.warning(
                "db.security.non_select_blocked",
                sql_preview=stripped[:120],
                reason="execute_select only permits SELECT statements",
            )
            raise UnsafeQueryError("Only SELECT statements are permitted in execute_select.")
        if ";" in stripped.rstrip(";"):
            log.warning(
                "db.security.multi_statement_blocked",
                sql_preview=stripped[:120],
                reason="semicolon detected — multiple statements not allowed",
            )
            raise UnsafeQueryError("Multiple statements (semicolon) are not allowed.")

        # A caller-supplied SELECT cannot have a per-table predicate injected into it, so the
        # restriction lives in the objects it names: plenum_scoped holds one self-filtering view
        # per table, and the caller is carried in transaction-local settings the views read.
        if scope.allocated_to_nothing(self._principal):
            log.info("db.execute_select.no_buildings_allocated", sql_preview=stripped[:120])
            return []

        # First statement of the transaction: nothing the caller sends below can write.
        await self._db.execute(text("SET TRANSACTION READ ONLY"))

        # The views are built by a migration that runs at another service's startup. Until it
        # has, this route has no restriction to apply — and the one thing it must not do then is
        # carry on against the base tables, which is precisely the unscoped behaviour being
        # removed. Refuse instead: a caller who sees an error asks; a caller who sees another
        # company's rows does not.
        if not await self._scoped_views_exist():
            log.error("db.execute_select.scoped_schema_missing", schema=scope.SCOPED_SCHEMA)
            raise UnsafeQueryError(
                "Custom SELECT is unavailable: the scoped views have not been created yet. "
                "They are built by migration udr_scoped_views.sql at startup."
            )

        scoped_sql = scope.redirect_to_scoped_schema(sql)
        for name, value in scope.session_settings(self._principal):
            # set_config(..., true) is transaction-local and takes bind parameters, which
            # SET LOCAL does not. Set on every request: these ride a pooled connection, and a
            # value left from the previous caller would scope this query to their company.
            await self._db.execute(
                text("SELECT set_config(:name, :value, true)"),
                {"name": name, "value": value},
            )
        # Covers any table named without a schema; the rewrite above covers qualified ones.
        await self._db.execute(
            text(f"SET LOCAL search_path TO {scope.SCOPED_SCHEMA}, public")
        )

        log.debug(
            "db.execute_select.start",
            sql_preview=stripped[:120],
            redirected=scoped_sql != sql,
            param_count=len(params) if params else 0,
        )
        sent = params or {}
        bound = coerce_date_params(sent)
        if bound == sent:
            result = await self._db.execute(text(scoped_sql), sent)
        else:
            # Dates bound as dates; inside a savepoint, so a query that wanted the text can run
            # again with the strings as sent (a varchar compared with a date-shaped code).
            try:
                async with self._db.begin_nested():
                    result = await self._db.execute(text(scoped_sql), bound)
            except DBAPIError as exc:
                log.info("db.execute_select.dates_as_text", error=str(exc)[:160])
                result = await self._db.execute(text(scoped_sql), sent)
        rows = result.fetchmany(settings.max_query_rows)
        keys = getattr(result, "keys", None)
        names = unique_column_names(list(keys())) if callable(keys) else None
        serialized = [_serialize_row(dict(zip(names, tuple(r))) if names is not None else dict(r._mapping))
                      for r in rows]
        log.info(
            "db.execute_select.done",
            rows_returned=len(serialized),
            sql_preview=stripped[:120],
        )
        return serialized

    # ── Write operations ──────────────────────────────────────────────────────

    async def create_record(self, table: str, data: dict[str, Any]) -> dict:
        log.debug(
            "db.create_record.start",
            table=table,
            columns=list(data.keys()),
        )
        _validate_ident(table)
        _refuse_audit_write(table)
        await self._assert_table_exists(table)
        for col in data:
            _validate_ident(col)
        await self._refuse_retired_vendor_refs(data)

        # An INSERT has no WHERE to restrict, so the equivalent guard is the value written:
        # a caller who is scoped to a company may only create rows IN that company. Left
        # unguarded, the row-level filter on every read would be trivially side-stepped by
        # inserting a row labelled with somebody else's company.
        data = await self._scoped_insert_values(table, data)

        cols = ", ".join(f'"{c}"' for c in data)
        placeholders = ", ".join(f":v_{c}" for c in data)
        named = {f"v_{c}": v for c, v in data.items()}

        result = await self._db.execute(
            text(f'INSERT INTO {SCHEMA}."{table}" ({cols}) VALUES ({placeholders}) RETURNING *'),
            named,
        )
        await self._db.commit()
        row = result.fetchone()
        serialized = _serialize_row(dict(row._mapping))  # type: ignore[union-attr]
        log.info(
            "db.create_record.done",
            table=table,
            columns_written=list(data.keys()),
            record_id=serialized.get("id"),
        )
        return serialized

    async def update_record(
        self,
        table: str,
        record_id: Any,
        data: dict[str, Any],
        id_column: str = "id",
    ) -> dict:
        log.debug(
            "db.update_record.start",
            table=table,
            record_id=record_id,
            id_column=id_column,
            columns=list(data.keys()),
        )
        _validate_ident(table)
        _validate_ident(id_column)
        _refuse_audit_write(table)
        await self._assert_table_exists(table)
        for col in data:
            _validate_ident(col)

        set_clause = ", ".join(f'"{c}" = :u_{c}' for c in data)
        named = {f"u_{c}": v for c, v in data.items()}
        named["_rid"] = record_id

        # The same predicate as a read. An UPDATE that can reach a row the caller may not read
        # is the worse half of this bug: the row is not just visible, it is altered.
        scope_sql, scope_params = await self._scope(table)
        where = scope.combine(f'WHERE "{id_column}" = :_rid', scope_sql)
        named.update(scope_params)

        if table == _VENDORS:
            await self._refuse_vendor_lifecycle_edit(
                where, {"_rid": record_id, **scope_params}, data, record_id
            )
        await self._refuse_retired_vendor_refs(data)

        result = await self._db.execute(
            text(
                f'UPDATE {SCHEMA}."{table}" SET {set_clause} '
                f"{where} RETURNING *"
            ),
            named,
        )
        await self._db.commit()
        row = result.fetchone()
        if row is None:
            log.warning(
                "db.update_record.not_found",
                table=table,
                id_column=id_column,
                record_id=record_id,
            )
            raise RecordNotFoundError(
                f"No record in {table} where {id_column} = {record_id!r}"
            )
        serialized = _serialize_row(dict(row._mapping))
        log.info(
            "db.update_record.done",
            table=table,
            id_column=id_column,
            record_id=record_id,
            columns_updated=list(data.keys()),
        )
        return serialized

    async def delete_record(
        self,
        table: str,
        record_id: Any,
        id_column: str = "id",
    ) -> bool:
        log.debug(
            "db.delete_record.start",
            table=table,
            record_id=record_id,
            id_column=id_column,
        )
        _validate_ident(table)
        _validate_ident(id_column)
        if table == _VENDORS:
            # Before any statement, whatever the key column: a vendor deleted here would skip
            # the dry run, the unassigning and the trail entry.
            log.warning("db.delete_record.vendor_refused", record_id=record_id,
                        id_column=id_column)
            raise VendorWriteRefused(403, "use_vendor_delete", _USE_VENDOR_DELETE)
        _refuse_audit_write(table)
        await self._assert_table_exists(table)

        scope_sql, scope_params = await self._scope(table)
        where = scope.combine(f'WHERE "{id_column}" = :rid', scope_sql)
        result = await self._db.execute(
            text(
                f'DELETE FROM {SCHEMA}."{table}" '
                f'{where} RETURNING "{id_column}"'
            ),
            {"rid": record_id, **scope_params},
        )
        await self._db.commit()
        deleted = result.fetchone() is not None
        if deleted:
            log.info(
                "db.delete_record.done",
                table=table,
                id_column=id_column,
                record_id=record_id,
                deleted=True,
            )
        else:
            log.warning(
                "db.delete_record.not_found",
                table=table,
                id_column=id_column,
                record_id=record_id,
                deleted=False,
            )
        return deleted

    # ── Internal helpers ──────────────────────────────────────────────────────

    async def _refuse_vendor_lifecycle_edit(
        self,
        where: str,
        params: dict[str, Any],
        data: dict[str, Any],
        record_id: Any,
    ) -> None:
        """Raise if this UPDATE would edit a retired vendor, or retire one.

        Read with the UPDATE's own WHERE — key column and company scope — so it sees exactly
        the rows the UPDATE would write, and locked, so the vendor delete cannot retire one
        between this read and that write. A status that reads the same (NULL and 'active',
        'Active' and 'active') is not a change: a caller saving a whole row back is not
        deleting or reviving anything.
        """
        result = await self._db.execute(
            text(f"SELECT to_jsonb(t)->>'status' FROM {SCHEMA}.\"{_VENDORS}\" t "
                 f"{where} FOR UPDATE"),
            params,
        )
        current = [_vendor_status(s) for s in result.scalars().all()]
        if _DELETED in current:
            log.warning("db.update_record.vendor_deleted", record_id=record_id)
            raise VendorWriteRefused(
                409, "vendor_deleted",
                "This vendor has been deleted. Its record is kept as history and cannot be edited.",
            )
        # Only retiring is refused (reviving is the 409 above). active <-> inactive is an
        # ordinary edit, and nothing else in the platform sets it (12 Oct 2026).
        if "status" in data and _vendor_status(data["status"]).strip() == _DELETED:
            log.warning("db.update_record.vendor_status_refused", record_id=record_id)
            raise VendorWriteRefused(
                403, "use_vendor_delete",
                "A vendor cannot be marked deleted here. " + _USE_VENDOR_DELETE,
            )

    async def _refuse_retired_vendor_refs(self, data: dict[str, Any]) -> None:
        """Raise 409 if a vendor column in ``data`` names a retired vendor, 503 if unreadable.

        One status read for every vendor named, ids compared as lower-cased text (vendor ids
        are varchar with legacy values; a uuid may arrive in any case), FOR SHARE so a write
        racing the vendor delete waits for it and then reads 'deleted'. Not narrowed to the
        caller's company: a retired vendor is refused whoever's it is.
        """
        ids = sorted({str(v).strip().lower() for k, v in data.items()
                      if k in _VENDOR_REF_COLUMNS and v is not None and str(v).strip()})
        if not ids:
            return
        try:
            result = await self._db.execute(
                text(f"SELECT to_jsonb(v)->>'status' FROM {SCHEMA}.\"{_VENDORS}\" v "
                     "WHERE lower(v.id::text) = ANY(:_vendor_ids) FOR SHARE"),
                {"_vendor_ids": ids},
            )
            statuses = [_vendor_status(s) for s in result.scalars().all()]
        except SQLAlchemyError as exc:
            log.error("db.write.vendor_check_failed", error=str(exc)[:200])
            raise VendorWriteRefused(
                503, "vendor_check_failed",
                "We could not confirm this vendor is still current, so nothing was saved. "
                "Try again in a moment.",
            ) from exc
        if _DELETED in statuses:
            log.warning("db.write.retired_vendor_refused", vendor_ids=ids)
            raise VendorWriteRefused(
                409, "vendor_deleted",
                "This vendor has been deleted, so nothing new can be linked to it. "
                "Choose a current vendor.",
            )

    async def _assert_table_exists(self, table: str) -> None:
        # Before the existence check, not after: a denied table must not be distinguishable
        # from a missing one, and every read and write path already funnels through here.
        _assert_not_denied(table)
        result = await self._db.execute(
            text("""
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = :schema
                  AND table_name   = :table
                  AND table_type   = 'BASE TABLE'
            """),
            {"schema": SCHEMA, "table": table},
        )
        if result.fetchone() is None:
            log.warning(
                "db.security.table_not_found",
                table=table,
                schema=SCHEMA,
                reason="table does not exist in information_schema — request blocked",
            )
            raise TableNotFoundError(f"Table '{table}' not found in schema '{SCHEMA}'.")

    async def _assert_column_exists(self, table: str, column: str) -> None:
        result = await self._db.execute(
            text("""
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = :schema
                  AND table_name   = :table
                  AND column_name  = :col
            """),
            {"schema": SCHEMA, "table": table, "col": column},
        )
        if result.fetchone() is None:
            log.warning(
                "db.security.column_not_found",
                table=table,
                column=column,
                schema=SCHEMA,
            )
            raise ColumnNotFoundError(
                f"Column '{column}' not found in '{SCHEMA}.{table}'."
            )
