"""
Shared async HTTP client with retry and circuit breaker for all downstream services.

Retry strategy (tenacity):
  - Up to `max_attempts` attempts per call (default 3).
  - Retries on: connection errors, timeouts, 5xx responses.
  - Does NOT retry on 4xx — those are client errors that won't resolve on retry.
  - Exponential backoff: 1s → 2s → 4s (capped at 8s).

Circuit breaker (built-in, no extra dependency):
  - Per-service state, keyed by the `service` name passed to request().
  - Opens after 5 consecutive failures; blocks all calls with RuntimeError while open.
  - Half-open probe attempt after 30 seconds to test recovery.
  - Resets fully on a successful response.

Usage:
    from .http_client import request as _request

    resp = await _request(
        "GET",
        settings.wo_management_base_url,
        f"/api/work-orders/{work_order_id}",
        service="wo_management",
        timeout=45.0,
    )
    return resp.json()

Pass max_attempts=1 for non-idempotent operations (import, rollback) where
retrying on a timeout could cause duplicate side effects.
"""
from __future__ import annotations

import re
import time
from typing import Any

from contextvars import ContextVar

import httpx
import structlog
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

log = structlog.get_logger(__name__)

# ──────────────────────────────────────────────────────────────────────────────
# Circuit breaker
# ──────────────────────────────────────────────────────────────────────────────

_FAILURE_THRESHOLD = 5
_RECOVERY_TIMEOUT = 30.0  # seconds before half-open probe


class _CircuitBreaker:
    def __init__(self, service: str) -> None:
        self.service = service
        self._failures = 0
        self._open = False
        self._opened_at = 0.0

    def allow_request(self) -> bool:
        if not self._open:
            return True
        # Allow one probe after recovery window — half-open state
        if time.monotonic() - self._opened_at >= _RECOVERY_TIMEOUT:
            log.info("circuit_breaker.half_open", service=self.service)
            return True
        return False

    def record_success(self) -> None:
        if self._open:
            log.info("circuit_breaker.closed", service=self.service)
        self._failures = 0
        self._open = False

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= _FAILURE_THRESHOLD and not self._open:
            self._open = True
            self._opened_at = time.monotonic()
            log.warning(
                "circuit_breaker.opened",
                service=self.service,
                failures=self._failures,
            )


_breakers: dict[str, _CircuitBreaker] = {}


def _breaker(service: str) -> _CircuitBreaker:
    if service not in _breakers:
        _breakers[service] = _CircuitBreaker(service)
    return _breakers[service]


# ──────────────────────────────────────────────────────────────────────────────
# Retry predicate
# ──────────────────────────────────────────────────────────────────────────────

#: A 5xx body naming one of these is the database refusing the query as written (a column or
#: table that does not exist, a bad cast) - svc-udr answers 500 for it. The same query fails the
#: same way every time (25 Nov 2026: `column v.specialty does not exist`, sent three times).
_WRONG_QUERY = re.compile(r"\b(ProgrammingError|DataError)\b")


def _is_transient(exc: BaseException) -> bool:
    """True for errors that are worth retrying, with the same request: transport failures (a timeout,
    a dropped connection), 5xx responses and 429 (rate limited). Never an authorisation (401/403) or a
    validation error (400/404/409/422): asking again cannot change those answers (Workstream A2).
    Nor a 5xx whose body says the query itself is wrong (_WRONG_QUERY)."""
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code >= 500:
            try:
                body = exc.response.text
            except Exception:  # noqa: BLE001 - an unread body says nothing either way
                body = ""
            return not _WRONG_QUERY.search(body)
        return code == 429
    return False


def _retry_span(service: str, method: str, path: str, max_attempts: int):
    """tenacity's before_sleep: the failed attempt as a span on the turn's trace (agents/trace.py)."""
    def note(state: Any) -> None:
        try:
            from .agents import trace as _trace

            exc = state.outcome.exception() if state.outcome is not None else None
            code = getattr(getattr(exc, "response", None), "status_code", None)
            why = (f"HTTP {code}" if code else type(exc).__name__) if exc is not None else None
            wait = getattr(getattr(state, "next_action", None), "sleep", None)
            _trace.on_retry(service, method, path, state.attempt_number, max_attempts, why, wait)
        except Exception:  # noqa: BLE001 - the trace never costs the call
            pass
    return note


# ──────────────────────────────────────────────────────────────────────────────
# Public request function
# ──────────────────────────────────────────────────────────────────────────────

#: The signed-in caller's Authorization header, set by the workflow endpoint for the life of
#: one request and forwarded on every call this service makes on that caller's behalf.
#: operations-intelligence now requires a caller on every route and scopes what it returns
#: to that caller's company and buildings — so a request made without this would be refused,
#: and one made with a service credential would see everything, which is worse. The user's
#: own token is the only thing that carries the right answer to "what may this call see".
caller_authorization: ContextVar[str | None] = ContextVar("caller_authorization", default=None)

#: The scope bar's country for this request (the client's X-Scope-Country header; the chat
#: socket's ``scope_country`` query value), forwarded beside the token. The identity service
#: turns it into the caller's buildings in that country and every service narrows its reads
#: to them — it can only narrow. None when the caller set no country.
caller_scope_country: ContextVar[str | None] = ContextVar("caller_scope_country", default=None)
SCOPE_COUNTRY_HEADER = "X-Scope-Country"

#: The scope bar's portfolio for this request (X-Scope-Portfolio; the socket's ``scope_portfolio``),
#: forwarded the same way and on the same reads as the country: the identity service holds it to
#: the caller's company and buildings. None when no portfolio is picked.
caller_scope_portfolio: ContextVar[str | None] = ContextVar("caller_scope_portfolio", default=None)
SCOPE_PORTFOLIO_HEADER = "X-Scope-Portfolio"
#: The scope bar's building (X-Scope-Building; the socket's ``scope_building``), on the same reads.
caller_scope_building: ContextVar[str | None] = ContextVar("caller_scope_building", default=None)
SCOPE_BUILDING_HEADER = "X-Scope-Building"

#: A superadmin's viewAsCompany() override (routes/workflow.py sets this on /run,
#: /run-stateful and /run-stateful-with-files, authorized exactly like the frontend's own
#: viewAsCompany — a non-superadmin naming a company that is not their own is refused
#: before this is ever set), default None for every normal caller. operations-intelligence
#: already accepts organization_id as an override on the routes the frontend calls directly
#: (Compliance, Vendors, Home, Users & access, Audit trail all switch to it), and the
#: *_engine_agent tool functions already accept and forward organization_id — nothing in the
#: chat/orchestrator path ever supplied one, so a superadmin's chat answers stayed scoped to
#: their own company's data (from the caller's own token) no matter which company the rest
#: of the app said they were viewing. Injected centrally here, at the one place every Phase 2
#: engine's HTTP call already passes through, rather than in each tool function individually.
caller_organization_id: ContextVar[str | None] = ContextVar("caller_organization_id", default=None)


#: The POST routes that only read: svc-udr's SELECT, the document agent's query and the graph's
#: expansion. Every other POST, PUT, PATCH or DELETE files, changes or removes something.
_READ_POSTS = ("/api/tables/query/select", "/api/agent/query", "/api/graph/expand-query")


def scope_country_reads(method: str, path: str) -> bool:
    """Whether a call carries the scope bar's country: reads only. The country narrows what is read;
    a write is held to the buildings the caller may write to, never to the country on the bar
    (15 Dec 2026 review: "record the BCA filing for <a Singapore building>" with US on the bar
    was refused by operations-intelligence, because the country rode the POST)."""
    m = (method or "").upper()
    return m in ("GET", "HEAD") or (m == "POST" and any((path or "").split("?")[0].endswith(r) for r in _READ_POSTS))


def caller_headers() -> dict[str, str]:
    """What request() adds for the signed-in caller, for a call that cannot go through it -- a
    multipart upload, a client held open across several calls.

    The migration, Fiix and schema-mapping agents talked to svc-ai-schema-mapper with bare
    httpx clients and sent no Authorization at all. That only worked because the schema-mapper
    asked nobody who was calling; it now does (6 Nov 2026), so these calls carry the person they
    are made for, exactly as request() does.

    For Hoistra's own services ONLY. Never pass this to a client pointed at a third party -- a
    CMMS, an LLM provider -- which has no business holding the caller's Hoistra token.
    """
    out: dict[str, str] = {}
    auth = caller_authorization.get()
    if auth:
        out["Authorization"] = auth
    acting = caller_organization_id.get()
    if acting:
        out["X-Acting-Organization-Id"] = str(acting)
    # No scope country here: these calls upload, migrate and map (writes). The scope bar's country
    # narrows what is read, never where something is filed (scope_country_reads).
    return out

#: The services that read `organization_id` as "superadmin: act as this company" and narrow
#: to it. operations-intelligence does on every register route. work-order-management does
#: too — every /api/maintenance route declares it "Superadmin only: act as this company" and
#: scopes to that company's buildings (routes/maintenance.py) — and it was left out of this
#: set on the belief that it had no per-company scoping. Measured 17 Sep 2026: a superadmin
#: viewing TechCorp saw 368 decisions on the Maintenance page and 374 in the chat, the six
#: extra at Town Hall, another company's building. UDR and doc-rag genuinely have no act-as
#: parameter and scope from the token alone; stamping them would be a stray query param.
_ORG_SCOPED_SERVICES = frozenset({"operations_intelligence", "wo_management"})

#: The page engines the router assigned this turn to, when it named no place for the
#: database catalogue. Compliance, vendor, energy, asset and maintenance questions are
#: answered from the page APIs so the chat agrees with the screen; the general loop still
#: holds every UDR tool, and a fanned-out or action-verb turn runs there. This is the rule
#: the routing note states, made a refusal: while the set is non-empty, a call to svc-udr
#: raises PageEngineOwnsThisTurn instead of reading a table. Empty (the default, and
#: whenever `udr` is one of the agents named) means the catalogue is open.
turn_page_engines: ContextVar[frozenset[str]] = ContextVar("turn_page_engines", default=frozenset())


#: True when the router named `udr` beside the page engines: the database half of the question
#: is real, but it runs inside task("udr"), whose sub-agent has the catalogue and the query
#: discipline. The general loop itself still may not read tables on such a turn. Measured
#: 17 Sep 2026 at 15:40: with the catalogue simply open, the general loop ran four SELECTs of
#: its own against the asset-condition tables, counted 6 where the Assets page engine says
#: 17, and the judge blocked a correct answer over the conflict it had created.
turn_catalogue_via_task: ContextVar[bool] = ContextVar("turn_catalogue_via_task", default=False)

#: True when the records agent runs beside a page engine because the question needs property records
#: the page engine does not read (phase2_intents.records_alongside). Then task("udr") is scoped in code
#: to the building the question names, else every building of the company holding the register
#: (meta_tools.RECORDS_ALONGSIDE_SCOPE), and the final writer leads with those figures
#: (final_answer.RECORDS_ALONGSIDE_LEAD). 11 Dec 2026: the udr sub-agent handed the question to the
#: records engine and the writer kept only the page engine's company-wide table.
turn_records_alongside: ContextVar[bool] = ContextVar("turn_records_alongside", default=False)

#: The sub-agent whose graph is running on this task, set by the task runner for the life of
#: the run; None in the general loop.
active_subagent: ContextVar[str | None] = ContextVar("active_subagent", default=None)


def catalogue_closed() -> frozenset[str] | None:
    """The page engines that own this turn if a svc-udr read must refuse here; None if it may go.

    Open when no page engine owns the turn. Open inside task("udr") when the router named udr.
    Closed everywhere else on an owned turn — including task("udr") on a turn the router did
    not give a database half.
    """
    owners = turn_page_engines.get()
    if not owners:
        return None
    if turn_catalogue_via_task.get() and active_subagent.get() == "udr":
        return None
    return owners


class PageEngineOwnsThisTurn(RuntimeError):
    """Raised in place of a UDR read on a turn the router gave to one or more page engines."""

    #: Guidance for the model, not a failure to say to the user: agents/evidence.py passes the whole
    #: text on as `guidance` (Workstream A3, 11 Nov 2026).
    for_model = True

    def __init__(self, engines: frozenset[str] | set[str]) -> None:
        self.engines = frozenset(engines)
        names = ", ".join(sorted(self.engines))
        super().__init__(
            f"This question was routed to the {names} page engine(s), which answer from the "
            "page's own API — the source of record for it. The database catalogue and direct "
            "table reads are closed for this turn: call task(\"<engine>\") with the user's "
            "question instead."
        )


async def request(
    method: str,
    base_url: str,
    path: str,
    *,
    service: str,
    timeout: float = 30.0,
    max_attempts: int = 3,
    **kwargs: Any,
) -> httpx.Response:
    """Make an async HTTP request with retry and circuit breaker.

    Args:
        method:       HTTP method — 'GET', 'POST', 'PATCH', 'DELETE'.
        base_url:     Service root URL (e.g. 'http://localhost:8007').
        path:         Request path (e.g. '/api/work-orders/').
        service:      Short name for circuit breaker tracking (e.g. 'wo_management').
        timeout:      Per-attempt timeout in seconds.
        max_attempts: Total attempts including the first. Use 1 to disable retries
                      for non-idempotent operations that must not run twice.
        **kwargs:     Forwarded to httpx.AsyncClient.request (json, params, etc.).

    Returns:
        httpx.Response with status already checked (raise_for_status called).

    Raises:
        RuntimeError:          When the circuit is open for this service.
        httpx.HTTPStatusError: On 4xx or persistent 5xx after all attempts.
        httpx.TransportError:  On persistent connection/timeout failures.
    """
    from .agents.replay_guard import READ_METHODS, ReplayRefusedWrite, is_replay
    if is_replay() and str(method).upper() not in READ_METHODS:
        # A skill-lab replay measures an answer; it never raises a work order or sends mail.
        raise ReplayRefusedWrite(f"{method} {path} refused: this is a measurement replay")
    cb = _breaker(service)

    if service == "udr":
        _owners = catalogue_closed()
        if _owners:
            log.info("http_client.udr_closed_for_page_turn", engines=sorted(_owners), path=path)
            raise PageEngineOwnsThisTurn(_owners)

    if not cb.allow_request():
        raise RuntimeError(
            f"Service '{service}' is unavailable (circuit open). "
            f"Will retry automatically in ~{_RECOVERY_TIMEOUT:.0f}s."
        )

    async for attempt in AsyncRetrying(
        retry=retry_if_exception(_is_transient),
        stop=stop_after_attempt(max_attempts),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        before_sleep=_retry_span(service, method, path, max_attempts),
        reraise=True,
    ):
        with attempt:
            attempt_num = attempt.retry_state.attempt_number
            if attempt_num > 1:
                log.info(
                    "http_client.retry",
                    service=service,
                    method=method,
                    path=path,
                    attempt=attempt_num,
                )
            try:
                async with httpx.AsyncClient(base_url=base_url, timeout=timeout, follow_redirects=True) as client:
                    _auth = caller_authorization.get()
                    _has_own = 'Authorization' in {k.title(): v for k, v in (kwargs.get('headers') or {}).items()}
                    if _auth and not _has_own:
                        kwargs['headers'] = {**(kwargs.get('headers') or {}), 'Authorization': _auth}
                    # The company a superadmin is acting for travels as a header to every service,
                    # so svc-udr's raw SELECTs are scoped to it too (its principal reads it).
                    _reads = scope_country_reads(method, path)
                    _country = caller_scope_country.get() if _reads else None
                    if _country and SCOPE_COUNTRY_HEADER not in {k.title() for k in (kwargs.get('headers') or {})}:
                        kwargs['headers'] = {**(kwargs.get('headers') or {}), SCOPE_COUNTRY_HEADER: _country}
                    _portfolio = caller_scope_portfolio.get() if _reads else None
                    if _portfolio and SCOPE_PORTFOLIO_HEADER not in {k.title() for k in (kwargs.get('headers') or {})}:
                        kwargs['headers'] = {**(kwargs.get('headers') or {}), SCOPE_PORTFOLIO_HEADER: _portfolio}
                    _building = caller_scope_building.get() if _reads else None
                    if _building and SCOPE_BUILDING_HEADER not in {k.title() for k in (kwargs.get('headers') or {})}:
                        kwargs['headers'] = {**(kwargs.get('headers') or {}), SCOPE_BUILDING_HEADER: _building}
                    _acting = caller_organization_id.get()
                    if _acting and 'X-Acting-Organization-Id' not in {k.title() for k in (kwargs.get('headers') or {})}:
                        kwargs['headers'] = {**(kwargs.get('headers') or {}), 'X-Acting-Organization-Id': str(_acting)}
                    elif not _auth and not _has_own:
                        # Worth a line of its own. Downstream will answer 401 missing_token,
                        # the tool will return zero rows, and the agent will tell the user the
                        # service could not be reached — which reads as an outage rather than
                        # as a request that was never authenticated. This names it at the
                        # moment it happens, with the path, so the route that failed to carry
                        # the caller's token is identifiable rather than inferred.
                        log.warning(
                            "http_client.no_caller_token",
                            service=service, method=method, path=path,
                            note="calling without the caller's bearer; downstream will refuse "
                                 "this and the failure will surface as an unreachable service",
                        )
                    # A superadmin's viewAsCompany() override, same "don't touch what the
                    # caller already set" rule as the Authorization header above: a tool
                    # function that explicitly resolved its own organization_id (the LLM
                    # supplied one, or a future caller has a reason of its own) is left
                    # alone. Query-string only (`params`) — operations-intelligence's write
                    # routes (scan, verify, renewal-email) take their scope from the body and
                    # this must never reach into one uninvited.
                    # `params=None` counts as "no params", not as "leave alone": most of the
                    # maintenance tools pass None when the question named no building, and
                    # those are exactly the whole-estate reads where the company matters most.
                    _org = caller_organization_id.get()
                    _params = kwargs.get('params')
                    if _org and service in _ORG_SCOPED_SERVICES and (_params is None or isinstance(_params, dict)) \
                            and not (_params or {}).get('organization_id'):
                        kwargs['params'] = {**(_params or {}), 'organization_id': _org}
                    resp = await client.request(method, path, **kwargs)
                    resp.raise_for_status()
                    cb.record_success()
                    return resp
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code >= 500:
                    # A query the database refused as written says nothing about the service's
                    # health: it must not close svc-udr to everyone for 30 s (25 Nov 2026).
                    if _is_transient(exc):
                        cb.record_failure()
                    log.warning(
                        "http_client.server_error",
                        service=service,
                        status=exc.response.status_code,
                        attempt=attempt_num,
                    )
                raise
            except httpx.TransportError as exc:
                cb.record_failure()
                log.warning(
                    "http_client.transport_error",
                    service=service,
                    error=type(exc).__name__,
                    attempt=attempt_num,
                )
                raise

    # unreachable — tenacity reraises after exhausting attempts
    raise RuntimeError("Unreachable")  # pragma: no cover
