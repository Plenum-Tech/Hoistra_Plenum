"""
WO Engine agent tools — wraps svc-work-order-management (port 8007).

Two categories of tools:
  - Intelligent pipeline  : create_intelligent_work_order, trigger_ppm_work_order,
                            process_email_work_order
    These go through POST /api/chat/ which runs the full 15-step AI assessment
    (criticality, safety, compliance, asset intelligence, vendor scoring, scheduling,
    resource allocation, workspace pinning, journey log creation).

  - Dynamic approval      : suggest_approval_chain, request_approval_chain,
                            get_approval_chain, customize_approval_chain,
                            respond_to_approval_step
  - CRUD + lifecycle      : create_work_order, get_work_order, update_work_order,
                            list_work_orders, approve_work_order, close_work_order,
                            transition_work_order, get_work_order_history
    Direct REST endpoints — no AI pipeline, used when the user already has a WO ID
    or wants to bypass the assessment.

  - Reference lookups     : search_assets, get_asset_details, search_locations,
                            find_ppm_schedules, get_dashboard_stats
    Read-only helpers for pre-filling WO fields and answering asset questions.
"""
import json
import re
import uuid as _uuid
from datetime import date, timedelta
from typing import Any

import httpx
import structlog
from langchain_core.tools import tool

from .evidence import http_failure
from ..config import settings
from ..http_client import request as _request
from . import name_match

log = structlog.get_logger(__name__)

_TIMEOUT = 180.0      # intelligent pipeline can take >60s under load; avoid timeout/retry duplicates
_SERVICE = "wo_management"
_LAST_WO_CHAT_SESSION_ID: str | None = None
_LAST_WORK_ORDER_ID: str | None = None
_SESSION_WORK_ORDER_MAP: dict[str, str] = {}
_LAST_CREATE_ARGS: dict[str, Any] | None = None
_SESSION_CREATE_ARGS_MAP: dict[str, dict[str, Any]] = {}
_PENDING_APPROVAL_CONFIRM: str | None = None
_ORCH_TO_WO_CHAT_SESSION: dict[str, str] = {}


def _err(exc: Exception, op: str) -> dict:
    # Workstream A3 (11 Nov 2026): the service's response body and the exception go to the log;
    # the model gets a failure record in business words (agents/evidence.py), never the raw text.
    return http_failure(exc, service="wo", op=op)


def _orch_session_id() -> str | None:
    from .meta_tools import get_session_context

    sid = get_session_context()
    if sid and sid != "shared":
        return sid
    return None


def _resolve_wo_chat_session(session_id: str | None) -> str | None:
    """Map orchestrator session id to WO /api/chat session id when they differ."""
    if not session_id:
        return _LAST_WO_CHAT_SESSION_ID
    return _ORCH_TO_WO_CHAT_SESSION.get(session_id) or session_id


def _mirror_for_orchestrator_session(
    *,
    wo_chat_session: str | None = None,
    work_order_id: str | None = None,
    create_args: dict[str, Any] | None = None,
    awaiting_approval: bool = False,
) -> None:
    orch = _orch_session_id()
    if not orch:
        return
    if wo_chat_session:
        _ORCH_TO_WO_CHAT_SESSION[orch] = wo_chat_session
    if work_order_id:
        _SESSION_WORK_ORDER_MAP[orch] = work_order_id
    if create_args is not None:
        _SESSION_CREATE_ARGS_MAP[orch] = create_args
    if awaiting_approval:
        _mark_awaiting_approval_confirm(orch)


def _extract_work_order_id(payload: dict[str, Any]) -> str | None:
    """Best-effort extract of work_order_id from tool payload shapes."""
    wo = payload.get("work_order")
    if isinstance(wo, dict):
        wo_id = wo.get("work_order_id")
        if isinstance(wo_id, str) and wo_id:
            return wo_id
    wo_id = payload.get("work_order_id")
    if isinstance(wo_id, str) and wo_id:
        return wo_id
    return None


def _remember_context(payload: dict[str, Any], preferred_session_id: str | None = None) -> None:
    """Persist last WO chat session and WO ID for same-thread follow-up turns."""
    global _LAST_WO_CHAT_SESSION_ID, _LAST_WORK_ORDER_ID

    sid_payload = payload.get("session_id") if isinstance(payload.get("session_id"), str) else None
    sid_pref = preferred_session_id if isinstance(preferred_session_id, str) and preferred_session_id else None
    if sid_pref:
        _LAST_WO_CHAT_SESSION_ID = sid_pref
    elif sid_payload:
        _LAST_WO_CHAT_SESSION_ID = sid_payload

    wo_id = _extract_work_order_id(payload)
    if wo_id:
        _LAST_WORK_ORDER_ID = wo_id
        if sid_pref:
            _SESSION_WORK_ORDER_MAP[sid_pref] = wo_id
        if sid_payload:
            _SESSION_WORK_ORDER_MAP[sid_payload] = wo_id
        _mirror_for_orchestrator_session(
            wo_chat_session=sid_payload or sid_pref,
            work_order_id=wo_id,
        )


def _mark_awaiting_approval_confirm(session_id: str | None) -> None:
    global _PENDING_APPROVAL_CONFIRM
    orch = _orch_session_id()
    _PENDING_APPROVAL_CONFIRM = orch or session_id


def _clear_create_draft(session_id: str | None) -> None:
    global _LAST_CREATE_ARGS
    if session_id and session_id in _SESSION_CREATE_ARGS_MAP:
        del _SESSION_CREATE_ARGS_MAP[session_id]
    if not _SESSION_CREATE_ARGS_MAP:
        _LAST_CREATE_ARGS = None


def _remember_create_args(
    *,
    source: str,
    asset: str,
    location: str,
    issue_description: str,
    priority: str,
    request_type: str,
    requester_name: str,
    requester_email: str,
    requester_phone: str | None,
    session_id: str | None,
) -> None:
    """Cache last WO draft so a plain 'Yes' can create in same session."""
    global _LAST_CREATE_ARGS
    args = {
        "source": source,
        "asset": asset,
        "location": location,
        "issue_description": issue_description,
        "priority": priority,
        "request_type": request_type,
        "requester_name": requester_name,
        "requester_email": requester_email,
        "requester_phone": requester_phone,
    }
    _LAST_CREATE_ARGS = args
    if session_id:
        _SESSION_CREATE_ARGS_MAP[session_id] = args
    _mirror_for_orchestrator_session(wo_chat_session=session_id, create_args=args)


# ── Intelligent pipeline tools ────────────────────────────────────────────────

def _build_wo_chat_message(
    *,
    source: str,
    asset: str,
    location: str,
    issue_description: str,
    priority: str,
    request_type: str,
    requester_name: str,
    requester_email: str,
    requester_phone: str | None,
    assess_only: bool,
) -> str:
    header = (
        "ASSESSMENT ONLY — Run the full intelligence pipeline (search_assets, "
        "assess_criticality, safety, compliance, scheduling, allocate_resources, "
        "score_vendors). Do NOT call create_work_order or request_approval.\n"
        "Present the pre-create summary template and end with: "
        "'Would you like to proceed with creating this work order?'"
        if assess_only
        else (
            "USER CONFIRMED — Create the work order now with create_work_order "
            "using all assessed details from this session.\n"
            "Then present the post-create confirmation template including "
            "work_order_id, status, vendor, and auto_suggestion approval chain "
            "(names, roles, confidence_label, risk_score). Do NOT call "
            "suggest_approval_chain."
        )
    )
    parts = [
        header,
        f"Source: {source}",
        f"Asset: {asset}",
        f"Location: {location}",
        f"Issue: {issue_description}",
        f"Priority: {priority}",
        f"Request type: {request_type}",
        f"Requester: {requester_name} ({requester_email})",
    ]
    if requester_phone:
        parts.append(f"Phone: {requester_phone}")
    return "\n".join(parts)


async def _post_intelligent_chat(payload: dict[str, Any], op: str) -> dict:
    try:
        resp = await _request(
            "POST",
            settings.wo_management_base_url,
            "/api/chat/",
            service=_SERVICE,
            timeout=_TIMEOUT,
            json=payload,
        )
        result = resp.json()
        if isinstance(result, dict):
            sid = result.get("session_id") if isinstance(result.get("session_id"), str) else None
            if not sid and isinstance(payload.get("session_id"), str):
                sid = payload["session_id"]
            _remember_context(result, preferred_session_id=sid)
            if result.get("work_order") or _extract_work_order_id(result):
                _mark_awaiting_approval_confirm(_orch_session_id() or sid)
        return result
    except Exception as exc:
        return _err(exc, op)


def capture_work_order_from_tool_output(
    orchestrator_session_id: str,
    output: Any,
) -> None:
    """Persist WO id from any tool result so follow-up 'yes' / approval works in WS chat."""
    if isinstance(output, str):
        try:
            output = json.loads(output)
        except (json.JSONDecodeError, TypeError):
            m = re.search(r"(WO-\d+)", output, re.IGNORECASE)
            if m:
                _mirror_for_orchestrator_session(work_order_id=m.group(1).upper())
            return
    if not isinstance(output, dict):
        return
    _remember_context(output, preferred_session_id=orchestrator_session_id)
    wo_id = _extract_work_order_id(output)
    if wo_id:
        _mirror_for_orchestrator_session(
            wo_chat_session=output.get("session_id"),
            work_order_id=wo_id,
        )
        _mark_awaiting_approval_confirm(orchestrator_session_id)


def extract_work_order_id_from_text(text: str) -> str | None:
    m = re.search(r"(WO-\d{14,})", text or "", re.IGNORECASE)
    return m.group(1).upper() if m else None


@tool
async def prepare_intelligent_work_order(
    source: str,
    asset: str,
    location: str,
    issue_description: str,
    priority: str = "medium",
    request_type: str = "repair",
    requester_name: str = "System",
    requester_email: str = "system@plenum-tech.com",
    requester_phone: str | None = None,
    session_id: str | None = None,
) -> dict:
    """Run the full AI assessment and return a summary — do NOT create a work order yet.

    **Always call this first** when the user reports a new maintenance issue.
    Returns `session_id` (save it) and `reply` with asset, scheduling, vendor, compliance,
    and safety details. Ask the user to confirm before calling `create_intelligent_work_order`.

    Args:
        source: email, ppm, manual, tenant, internal, remediation, or chat.
        asset: Asset name or code (e.g. 'Central Chiller Unit #2', 'CHILLER-102').
        location: Building/zone (e.g. 'Building B - Basement 2').
        issue_description: Fault or maintenance need in plain language.
        priority: low, medium, high, urgent, or critical.
        request_type: repair, maintenance, inspection, or installation.
        requester_name: Defaults to System for orchestrator flows.
        requester_email: Defaults to system@plenum-tech.com.
        requester_phone: Optional phone.
        session_id: Optional existing WO chat session to continue.
    """
    message = _build_wo_chat_message(
        source=source,
        asset=asset,
        location=location,
        issue_description=issue_description,
        priority=priority,
        request_type=request_type,
        requester_name=requester_name,
        requester_email=requester_email,
        requester_phone=requester_phone,
        assess_only=True,
    )
    payload: dict[str, Any] = {"message": message}
    resolved_session_id = session_id or _LAST_WO_CHAT_SESSION_ID
    if resolved_session_id:
        payload["session_id"] = resolved_session_id
    result = await _post_intelligent_chat(payload, "prepare_intelligent")
    if isinstance(result, dict) and result.get("session_id"):
        _remember_context(result, preferred_session_id=resolved_session_id)
        sid = result.get("session_id") if isinstance(result.get("session_id"), str) else resolved_session_id
        _remember_create_args(
            source=source,
            asset=asset,
            location=location,
            issue_description=issue_description,
            priority=priority,
            request_type=request_type,
            requester_name=requester_name,
            requester_email=requester_email,
            requester_phone=requester_phone,
            session_id=sid,
        )
        result["phase"] = "pre_create_summary"
        result["next_step"] = (
            "Present reply to the user and ask to confirm creation. "
            "On yes/proceed, call confirm_intelligent_work_order_creation (or create_intelligent_work_order with same session_id)."
        )
    return result


@tool
async def create_intelligent_work_order(
    source: str,
    asset: str,
    location: str,
    issue_description: str,
    priority: str = "medium",
    request_type: str = "repair",
    requester_name: str = "System",
    requester_email: str = "system@plenum-tech.com",
    requester_phone: str | None = None,
    session_id: str | None = None,
) -> dict:
    """Create a work order after the user confirmed the pre-create summary.

    Call ONLY after `prepare_intelligent_work_order` and explicit user confirmation
    (yes, proceed, create it, go ahead). Pass the same `session_id` from the prepare step.

    Returns work_order with approval_suggestion / auto_suggestion — present the full
    post-create confirmation to the user. Do not call suggest_approval_chain.

    Args:
        source: Origin of the request — one of: email, ppm, manual, tenant, internal, remediation, chat.
        asset: Asset name or code the issue concerns (e.g. 'MOB-AHU-001', 'Chiller-3').
        location: Building or zone where the asset is located (e.g. 'Level 2 Plant Room').
        issue_description: Clear description of the fault or maintenance need.
        priority: Urgency — one of: low, medium, high, urgent, critical (default 'medium').
        request_type: Type of work — one of: repair, maintenance, inspection, installation.
        requester_name: Full name of the person raising the request.
        requester_email: Email address of the requester.
        requester_phone: Phone number of the requester (optional).
        session_id: **Required** — session_id returned by prepare_intelligent_work_order.
    """
    message = _build_wo_chat_message(
        source=source,
        asset=asset,
        location=location,
        issue_description=issue_description,
        priority=priority,
        request_type=request_type,
        requester_name=requester_name,
        requester_email=requester_email,
        requester_phone=requester_phone,
        assess_only=False,
    )
    payload: dict[str, Any] = {"message": message}
    resolved_session_id = session_id or _LAST_WO_CHAT_SESSION_ID
    if resolved_session_id:
        payload["session_id"] = resolved_session_id

    result = await _post_intelligent_chat(payload, "create_intelligent")
    if isinstance(result, dict):
        _remember_context(result, preferred_session_id=resolved_session_id)
    if isinstance(result, dict) and result.get("work_order"):
        result["phase"] = "post_create_confirmation"
        wo_sid = resolved_session_id or result.get("session_id")
        _clear_create_draft(wo_sid)
        _clear_create_draft(_orch_session_id())
        _mark_awaiting_approval_confirm(wo_sid if isinstance(wo_sid, str) else None)
        _mirror_for_orchestrator_session(
            wo_chat_session=wo_sid if isinstance(wo_sid, str) else None,
            awaiting_approval=True,
        )
    return result


@tool
async def confirm_intelligent_work_order_creation(
    session_id: str | None = None,
) -> dict:
    """Create WO from the cached draft in the same chat session.

    Use this for short confirmations like "yes", "proceed", "create it".
    It reuses details captured by prepare_intelligent_work_order.
    """
    sid = _resolve_wo_chat_session(session_id) or _LAST_WO_CHAT_SESSION_ID
    orch = session_id or _orch_session_id()
    args = _SESSION_CREATE_ARGS_MAP.get(orch or "") if orch else None
    args = args or (_SESSION_CREATE_ARGS_MAP.get(sid or "") if sid else None)
    args = args or _LAST_CREATE_ARGS
    if not args:
        return {
            "error": (
                "No pending work order draft found in this session. "
                "Please provide the work order details again."
            )
        }
    message = _build_wo_chat_message(
        source=args["source"],
        asset=args["asset"],
        location=args["location"],
        issue_description=args["issue_description"],
        priority=args["priority"],
        request_type=args["request_type"],
        requester_name=args["requester_name"],
        requester_email=args["requester_email"],
        requester_phone=args.get("requester_phone"),
        assess_only=False,
    )
    payload: dict[str, Any] = {"message": message}
    if sid:
        payload["session_id"] = sid
    result = await _post_intelligent_chat(payload, "confirm_intelligent")
    if isinstance(result, dict):
        _remember_context(result, preferred_session_id=sid)
    if isinstance(result, dict) and result.get("work_order"):
        result["phase"] = "post_create_confirmation"
        _clear_create_draft(sid)
        _clear_create_draft(_orch_session_id())
        _mark_awaiting_approval_confirm(sid)
        _mirror_for_orchestrator_session(wo_chat_session=sid, awaiting_approval=True)
    return result


@tool
async def trigger_ppm_work_order(
    schedule_id: str,
    asset_id: str,
    asset_name: str,
    description: str,
    maintenance_type: str | None = None,
    next_due_date: str | None = None,
    frequency: str | None = None,
) -> dict:
    """Trigger a Planned Preventive Maintenance (PPM) work order from a schedule.

    Called when a PPM schedule is due. The AI agent looks up the asset, runs
    scheduling and resource tools, and creates the work order automatically.
    Returns the created work order along with the agent reply.

    Args:
        schedule_id: UUID of the PPM schedule that triggered this run.
        asset_id: Asset identifier (UUID or asset_code).
        asset_name: Human-readable asset name (e.g. 'AHU-Level-3').
        description: Description of the planned maintenance task.
        maintenance_type: Type of maintenance (e.g. 'quarterly_service').
        next_due_date: ISO date when this task is due (YYYY-MM-DD).
        frequency: Schedule frequency (e.g. 'monthly', 'quarterly').
    """
    payload: dict[str, Any] = {
        "schedule_id": schedule_id,
        "asset_id": asset_id,
        "asset_name": asset_name,
        "description": description,
    }
    if maintenance_type:
        payload["maintenance_type"] = maintenance_type
    if next_due_date:
        payload["next_due_date"] = next_due_date
    if frequency:
        payload["frequency"] = frequency

    try:
        resp = await _request(
            "POST", settings.wo_management_base_url, "/api/chat/ppm",
            service=_SERVICE, timeout=_TIMEOUT, json=payload,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "trigger_ppm")


@tool
async def process_email_work_order(
    subject: str | None = None,
    body: str | None = None,
    sender_name: str | None = None,
    sender_email: str | None = None,
    asset: str | None = None,
    location: str | None = None,
) -> dict:
    """Create a work order by processing an incoming maintenance request email.

    The AI agent extracts the issue, looks up the asset, and either creates a work
    order automatically or asks clarifying questions. Provide as much context as
    available from the email.

    Args:
        subject: Email subject line.
        body: Full email body text.
        sender_name: Name of the person who sent the email.
        sender_email: Email address of the sender.
        asset: Asset name/code if already known or mentioned in the email.
        location: Location if already known or mentioned in the email.
    """
    payload: dict[str, Any] = {}
    if subject:
        payload["subject"] = subject
    if body:
        payload["body"] = body
    if sender_name:
        payload["sender_name"] = sender_name
    if sender_email:
        payload["sender_email"] = sender_email
    if asset:
        payload["asset"] = asset
    if location:
        payload["location"] = location

    try:
        resp = await _request(
            "POST", settings.wo_management_base_url, "/api/chat/email",
            service=_SERVICE, timeout=_TIMEOUT, json=payload,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "process_email")


# ── Dynamic approval tools ───────────────────────────────────────────────────

@tool
async def suggest_approval_chain(
    work_type: str,
    priority: str,
    location: str | None = None,
    estimated_cost: float = 0,
    asset_category: str | None = None,
    work_order_id: str | None = None,
) -> dict:
    """Preview the approval chain for an existing WO or a what-if (no WO created).

    Do NOT call before create_work_order or create_intelligent_work_order — those tools
    already return approval_suggestion / auto_suggestion after the WO is created.

    Use only when: (1) the user asks who would approve without creating a WO, or
    (2) refreshing the chain for an existing work_order_id.

    Args:
        work_type: Request type — repair, maintenance, inspection, hvac, etc.
        priority: low, medium, high, urgent, or critical.
        location: Building or zone name.
        estimated_cost: Estimated cost in AED (default 0).
        asset_category: Asset category for matching (e.g. HVAC, Electrical).
        work_order_id: WO ID after create (recommended) or omit for preview-only.
    """
    payload: dict[str, Any] = {
        "work_type": work_type,
        "priority": priority,
        "location": location or "",
        "estimated_cost": estimated_cost,
        "asset_category": asset_category or work_type,
        "work_order_id": work_order_id,
    }
    try:
        resp = await _request(
            "POST", settings.wo_management_base_url, "/api/work-orders/suggest-approval",
            service=_SERVICE, timeout=_TIMEOUT, json=payload,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "suggest_approval_chain")


@tool
async def request_approval_chain(
    work_order_id: str | None = None,
    approval_type: str = "preparation",
    session_id: str | None = None,
) -> dict:
    """Commit the dynamic multi-step approval chain for a pending work order.

    Creates one approval request per step; only step 1 is notified immediately.
    Later steps unblock when the prior approver approves via respond_to_approval_step.

    Call after create_work_order / create_intelligent_work_order once the user confirms the
    auto_suggestion chain from the create result.

    Args:
        work_order_id: Work order in pending_approval status. Optional when session_id has context.
        approval_type: preparation, final, or simple (default preparation).
        session_id: Optional WO chat session ID to resolve latest WO automatically.
    """
    resolved_wo_id = work_order_id
    if not resolved_wo_id:
        # This session's own work order only. The process-wide _LAST_WORK_ORDER_ID and
        # _LAST_WO_CHAT_SESSION_ID are whichever session touched one last - possibly another
        # company's - and an approval or approver email must never go to it (29 Oct 2026).
        sid = _resolve_wo_chat_session(session_id)
        orch = session_id or _orch_session_id()
        if orch:
            resolved_wo_id = _SESSION_WORK_ORDER_MAP.get(orch)
        if not resolved_wo_id and sid:
            resolved_wo_id = _SESSION_WORK_ORDER_MAP.get(sid)
    if not resolved_wo_id:
        return {
            "error": (
                "No work order ID available in session context. "
                "Provide work_order_id, or create a work order first in the same chat session."
            )
        }
    try:
        resp = await _request(
            "POST",
            settings.wo_management_base_url,
            f"/api/work-orders/{resolved_wo_id}/request-approval",
            service=_SERVICE,
            timeout=_TIMEOUT,
            json={"approval_type": approval_type},
        )
        result = resp.json()
        if isinstance(result, dict):
            _remember_context(result, preferred_session_id=session_id or _LAST_WO_CHAT_SESSION_ID)
            result.setdefault("work_order_id", resolved_wo_id)
            global _PENDING_APPROVAL_CONFIRM
            _PENDING_APPROVAL_CONFIRM = None
        return result
    except Exception as exc:
        return _err(exc, "request_approval_chain")


@tool
async def send_approval_request_email(
    work_order_id: str | None = None,
    step_order: int = 1,
    session_id: str | None = None,
) -> dict:
    """Send the Outlook approval-request email to the designated approver.

    Uses the same NotificationService / Microsoft Graph pipeline as the WO email agent.
    Call after `request_approval_chain` when the user confirms the chain and asks to
    email the approver (e.g. Carlos Garcia).

    Args:
        work_order_id: Work order ID. Optional if session_id maps to a recent WO.
        step_order: Chain step to notify (default 1 = first approver).
        session_id: Orchestrator or WO chat session for context lookup.
    """
    resolved_wo_id = work_order_id
    if not resolved_wo_id:
        # This session's own work order only. The process-wide _LAST_WORK_ORDER_ID and
        # _LAST_WO_CHAT_SESSION_ID are whichever session touched one last - possibly another
        # company's - and an approval or approver email must never go to it (29 Oct 2026).
        sid = _resolve_wo_chat_session(session_id)
        orch = session_id or _orch_session_id()
        if orch:
            resolved_wo_id = _SESSION_WORK_ORDER_MAP.get(orch)
        if not resolved_wo_id and sid:
            resolved_wo_id = _SESSION_WORK_ORDER_MAP.get(sid)
    if not resolved_wo_id:
        return {
            "error": (
                "No work order ID in session. Provide work_order_id or create/confirm a WO first."
            )
        }
    try:
        resp = await _request(
            "POST",
            settings.wo_management_base_url,
            f"/api/work-orders/{resolved_wo_id}/send-approval-email?step_order={step_order}",
            service=_SERVICE,
            timeout=_TIMEOUT,
        )
        result = resp.json()
        if isinstance(result, dict):
            result.setdefault("work_order_id", resolved_wo_id)
        return result
    except Exception as exc:
        return _err(exc, "send_approval_request_email")


@tool
async def get_approval_chain(work_order_id: str) -> dict:
    """Get the full multi-step approval chain for a work order (all steps and statuses).

    Args:
        work_order_id: Work order ID.
    """
    try:
        resp = await _request(
            "GET",
            settings.wo_management_base_url,
            f"/api/work-orders/{work_order_id}/approval-chain",
            service=_SERVICE,
            timeout=_TIMEOUT,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "get_approval_chain")


def format_work_order_status_track(track: dict[str, Any]) -> str:
    """Human-readable status report (uses API formatted_summary when present)."""
    if isinstance(track, dict) and track.get("formatted_summary"):
        return str(track["formatted_summary"])
    if not track or track.get("error"):
        return track.get("error") or track.get("message") or "Could not load work order status."
    if not track.get("found"):
        return f"Work order {track.get('work_order_id', '?')} was not found."
    return track.get("summary_message") or "Status loaded."


@tool
async def get_work_order_status_track(work_order_id: str) -> dict:
    """Full work order tracking: lifecycle status, multi-step approval, technician, scheduling, holds, history.

    Use this (not get_work_order alone) when the user asks for status, progress, track, or where a WO stands.

    Args:
        work_order_id: Work order ID (e.g. WO-202605271502250185) or its register code (WO-1042).
    """
    async def _track(key: str):
        resp = await _request(
            "GET",
            settings.wo_management_base_url,
            f"/api/work-orders/{key}/status-track",
            service=_SERVICE,
            timeout=_TIMEOUT,
        )
        return resp.json()

    try:
        try:
            track = await _track(work_order_id)
        except httpx.HTTPStatusError as exc:
            # The track is keyed on the work order's id only. A register code people quote
            # (WO-1042) is turned into that id by the work-order read, which takes either and
            # checks the caller's building (29 Oct 2026). A code on no work order stays a 404.
            if exc.response.status_code != 404:
                raise
            wo = (await _request("GET", settings.wo_management_base_url, f"/api/work-orders/{work_order_id}",
                                 service=_SERVICE, timeout=_TIMEOUT)).json()
            key = str((wo or {}).get("work_order_id") or "") if isinstance(wo, dict) else ""
            if not key or key == str(work_order_id):
                raise
            track = await _track(key)
        if isinstance(track, dict) and track.get("found"):
            track["formatted_summary"] = format_work_order_status_track(track)
            # Response and completion judged on their own from the record (agents/wo_sla.py,
            # 2 Nov 2026): sla_due_at is the completion due time, not the response target.
            from . import wo_sla

            check = await wo_sla.sla_check(work_order_id)
            if check:
                track["sla_check"] = check
        return track
    except Exception as exc:
        return _err(exc, "get_work_order_status_track")


@tool
async def customize_approval_chain(
    work_order_id: str,
    chain: list[dict],
) -> dict:
    """Override pending approval chain steps before any approver has acted.

    Args:
        work_order_id: Work order ID.
        chain: List of {"step": 1, "email": "user@company.com"} overrides per step.
    """
    try:
        resp = await _request(
            "PATCH",
            settings.wo_management_base_url,
            f"/api/work-orders/{work_order_id}/customize-chain",
            service=_SERVICE,
            timeout=_TIMEOUT,
            json={"chain": chain},
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "customize_approval_chain")


@tool
async def respond_to_approval_step(
    approval_request_id: str,
    approved: bool,
    notes: str | None = None,
) -> dict:
    """Approve or reject one step in a multi-step approval chain.

    On approve: unblocks the next approver if more steps remain; otherwise WO moves to preparing.
    On reject: closes the entire work order.

    Args:
        approval_request_id: e.g. APR-WO-20260101-L1 (from get_approval_chain or request_approval_chain).
        approved: True to approve this step, False to reject.
        notes: Optional approver notes.
    """
    params: dict[str, Any] = {"approved": approved}
    if notes:
        params["notes"] = notes
    try:
        resp = await _request(
            "POST",
            settings.wo_management_base_url,
            f"/api/work-orders/approvals/{approval_request_id}/respond",
            service=_SERVICE,
            timeout=_TIMEOUT,
            params=params,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "respond_approval_step")


# ── CRUD + lifecycle tools ────────────────────────────────────────────────────

@tool
async def create_work_order(
    source: str,
    asset: str,
    location: str,
    issue_description: str,
    requester_name: str,
    requester_email: str,
    priority: str = "medium",
    request_type: str = "repair",
    requester_phone: str | None = None,
) -> dict:
    """Create a work order directly without the AI assessment pipeline.

    Use when you already know all details. For new user requests, prefer
    create_intelligent_work_order. On success returns approval_suggestion and auto_suggestion
    for the new WO — show the user before request_approval_chain.

    Args:
        source: Origin — one of: email, ppm, manual, tenant, internal, remediation.
        asset: Asset name or code (e.g. 'MOB-AHU-001').
        location: Location of the asset (e.g. 'Level 2 Plant Room').
        issue_description: Description of the fault or task.
        requester_name: Full name of requester.
        requester_email: Email of requester.
        priority: One of: low, medium, high, urgent, critical.
        request_type: One of: repair, maintenance, inspection, installation.
        requester_phone: Phone number (optional).
    """
    payload: dict[str, Any] = {
        "source": source,
        "asset": asset,
        "location": location,
        "issue_description": issue_description,
        "requester_name": requester_name,
        "requester_email": requester_email,
        "priority": priority,
        "request_type": request_type,
    }
    if requester_phone:
        payload["requester_phone"] = requester_phone

    try:
        resp = await _request(
            "POST", settings.wo_management_base_url, "/api/work-orders/",
            service=_SERVICE, timeout=_TIMEOUT, json=payload,
        )
        result = resp.json()
        if isinstance(result, dict):
            _remember_context(result, preferred_session_id=_LAST_WO_CHAT_SESSION_ID)
            wo_id = _extract_work_order_id(result)
            if wo_id:
                _clear_create_draft(_orch_session_id())
                _mark_awaiting_approval_confirm(_orch_session_id())
                _mirror_for_orchestrator_session(work_order_id=wo_id, awaiting_approval=True)
        return result
    except Exception as exc:
        return _err(exc, "create")


@tool
async def get_work_order(work_order_id: str) -> dict:
    """Get full details of a single work order by its ID.

    Returns all fields: status, priority, asset, location, issue description,
    requester, vendor, scheduled date/time, CMMS ID, journey log ID, and timestamps.

    Args:
        work_order_id: Work order ID (e.g. 'WO-20240115143022123456').
    """
    try:
        resp = await _request(
            "GET", settings.wo_management_base_url, f"/api/work-orders/{work_order_id}",
            service=_SERVICE, timeout=_TIMEOUT,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "get")


@tool
async def update_work_order(
    work_order_id: str,
    vendor: str | None = None,
    scheduled_date: str | None = None,
    scheduled_time: str | None = None,
    estimated_duration: float | None = None,
    inspection_required: bool | None = None,
    special_requirements: str | None = None,
    cmms_work_order_id: str | None = None,
) -> dict:
    """Update editable fields on an existing work order.

    Only pass the fields you want to change. All fields are optional.
    This does not change the work order status — use transition_work_order for that.

    Args:
        work_order_id: ID of the work order to update.
        vendor: Assigned vendor name or company.
        scheduled_date: Planned date for the work (ISO format YYYY-MM-DD).
        scheduled_time: Planned time for the work (HH:MM format).
        estimated_duration: Estimated work duration in hours (must be positive).
        inspection_required: Whether a post-work inspection is required.
        special_requirements: Any special access, permits, or PPE requirements.
        cmms_work_order_id: ID from the external CMMS system (Maximo/SAP).
    """
    payload: dict[str, Any] = {}
    if vendor is not None:
        payload["vendor"] = vendor
    if scheduled_date is not None:
        payload["scheduled_date"] = scheduled_date
    if scheduled_time is not None:
        payload["scheduled_time"] = scheduled_time
    if estimated_duration is not None:
        payload["estimated_duration"] = estimated_duration
    if inspection_required is not None:
        payload["inspection_required"] = inspection_required
    if special_requirements is not None:
        payload["special_requirements"] = special_requirements
    if cmms_work_order_id is not None:
        payload["cmms_work_order_id"] = cmms_work_order_id

    try:
        resp = await _request(
            "PATCH", settings.wo_management_base_url, f"/api/work-orders/{work_order_id}",
            service=_SERVICE, timeout=_TIMEOUT, json=payload,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "update")


@tool
async def list_work_orders(
    status: str | None = None,
    priority: str | None = None,
    source: str | None = None,
    asset: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    page: int = 1,
    limit: int = 50,
) -> list[dict]:
    """List work orders with optional filters. Returns a paginated list of WO summaries.

    Args:
        status: Filter by status — one of: pending_approval, preparing, prepared, active, completed, closed.
        priority: Filter by priority — one of: low, medium, high, urgent, critical.
        source: Filter by source — one of: email, ppm, manual, tenant, internal, remediation.
        asset: Filter to WOs for a specific asset — its name or code however it is typed (word
            order, punctuation, a code without its hyphen, one letter wrong are all found).
        from_date: Start of date range in ISO format (YYYY-MM-DD).
        to_date: End of date range in ISO format (YYYY-MM-DD).
        page: Page number (default 1).
        limit: Records per page — max 200 (default 50).
    """
    params: dict[str, Any] = {"page": page, "limit": min(limit, 200)}
    if status:
        params["status"] = status
    if priority:
        params["priority"] = priority
    if source:
        params["source"] = source
    if from_date:
        params["from_date"] = from_date
    if to_date:
        params["to_date"] = to_date

    async def _read(term: str) -> list:
        resp = await _request(
            "GET", settings.wo_management_base_url, "/api/work-orders/",
            service=_SERVICE, timeout=_TIMEOUT, params={**params, "asset": term},
        )
        body = resp.json()
        return body if isinstance(body, list) else []

    try:
        if not asset:
            resp = await _request(
                "GET", settings.wo_management_base_url, "/api/work-orders/",
                service=_SERVICE, timeout=_TIMEOUT, params=params,
            )
            return resp.json()
        # The route's `asset` is ILIKE '%text%' on the order's asset text: "Building 7" also
        # matched "Building 70", and "RT5 Crossrail" missed "RT5, Crossrail". Orders on the asset
        # are kept by the shared ladder instead, at any rung but close spelling — which is used only
        # when nothing nearer is on an order (29 Oct 2026).
        if not name_match.meaningful(asset, _ASSET_KIND_WORDS):
            return [_names_nothing(asset, "asset")]
        rows, top = await _find_named(asset, _read, lambda r: [r.get("asset")],
                                      lambda r: str(r.get("work_order_id") or id(r)), _ASSET_KIND_WORDS,
                                      keep="filter")
        return _noted(rows[: min(limit, 200)], asset, top)
    except Exception as exc:
        return [_err(exc, "list")]


@tool
async def transition_work_order(
    work_order_id: str,
    new_status: str,
    notes: str | None = None,
) -> dict:
    """Transition a work order to a new status.

    Valid transitions (state machine):
      pending_approval → preparing | closed
      preparing        → prepared | closed
      prepared         → active | preparing | closed
      active           → completed | closed
      completed        → closed

    Args:
        work_order_id: ID of the work order to transition.
        new_status: Target status — one of: pending_approval, preparing, prepared, active, completed, closed.
        notes: Optional notes explaining the status change (written to history).
    """
    payload: dict[str, Any] = {"new_status": new_status}
    if notes:
        payload["notes"] = notes

    try:
        resp = await _request(
            "PATCH", settings.wo_management_base_url, f"/api/work-orders/{work_order_id}/status",
            service=_SERVICE, timeout=_TIMEOUT, json=payload,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "transition")


@tool
async def approve_work_order(work_order_id: str) -> dict:
    """Fast-path approve: single-step legacy endpoint (pending_approval → preparing).

    Prefer request_approval_chain + respond_to_approval_step when using dynamic
    multi-step approval. Use this only for simple single-approver WOs without a chain.

    Args:
        work_order_id: ID of the work order to approve.
    """
    try:
        resp = await _request(
            "POST", settings.wo_management_base_url, f"/api/work-orders/{work_order_id}/approve",
            service=_SERVICE, timeout=_TIMEOUT,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "approve")


@tool
async def close_work_order(work_order_id: str, notes: str | None = None) -> dict:
    """Close a work order from any open status.

    Sets status to 'closed'. Closing is a terminal state — the work order
    cannot be reopened. Use this when work is complete or cancelled.

    Args:
        work_order_id: ID of the work order to close.
        notes: Optional closing notes or reason (e.g. 'Work completed, asset operational').
    """
    payload: dict[str, Any] = {"new_status": "closed"}
    if notes:
        payload["notes"] = notes

    try:
        resp = await _request(
            "PATCH", settings.wo_management_base_url, f"/api/work-orders/{work_order_id}/status",
            service=_SERVICE, timeout=_TIMEOUT, json=payload,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "close")


@tool
async def get_work_order_history(work_order_id: str) -> list[dict]:
    """Get the full status change history of a work order.

    Returns a chronological list of all status transitions with timestamps,
    actor notes, and milestone information. Useful for audit trails and
    understanding how a WO progressed.

    Args:
        work_order_id: ID of the work order to get history for.
    """
    try:
        resp = await _request(
            "GET", settings.wo_management_base_url, f"/api/work-orders/{work_order_id}/history",
            service=_SERVICE, timeout=_TIMEOUT,
        )
        return resp.json()
    except Exception as exc:
        return [_err(exc, "history")]


# ── Reference lookup tools ────────────────────────────────────────────────────

# ── A name typed for an asset, a location or an order's asset (29 Oct 2026) ─────────────────
#
# "HOW MANY FLOORS IN JASMEET BUILDING" found nothing because every place that compares a typed
# name with a stored one did it its own way. These routes take a substring (`q`, `asset`) and
# compare it with ILIKE '%text%': "JASMEET BUILDING" missed "JASMEET", "tower hussain" missed
# "Hussain Tower", "RT5 Crossrail" missed "RT5, Crossrail", "B090765" missed "B-090765", "Jasmet"
# missed "JASMEET" — and "Building 7" found "Building 70" too. The tools now read candidates from
# the route and rank them by the shared ladder (agents/name_match.py, the rungs ontology_qa runs in
# SQL): exact, compact, phrase at a word start, every word in any order, close spelling only when
# one record is clearly closest. A name several records share returns all of them, never one; a
# phrase of kind words alone ("the asset", "the building") names nothing and reads nothing.

_BUILDING_KIND_WORDS = frozenset({"building", "buildings", "site", "sites", "property", "properties", "premises"})
_ASSET_KIND_WORDS = frozenset({"asset", "assets", "equipment"})
_LOCATION_KIND_WORDS = _BUILDING_KIND_WORDS | {"location", "locations"}
#: Rows read per candidate request before the ladder ranks them (the routes' own maximum).
_CANDIDATE_LIMIT = 200
#: Close-spelling candidate reads per name: one per three-letter piece of a word.
_MAX_FRAGMENT_READS = 4


def _looks_like_uuid(value) -> bool:
    try:
        _uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _anchor_terms(core_words: list[str]) -> list[str]:
    """Single pieces of a name to read candidates by when no substring of the phrase can find
    them: the longest words, a code split into its letters and digits ("B090765" -> "090765"),
    never a piece so short it is inside half the register."""
    out: list[str] = []
    for w in core_words:
        for p in ([w] if (w.isalpha() or w.isdigit()) else re.findall(r"[a-z]+|[0-9]+", w)):
            if (len(p) >= 3 or (p.isdigit() and len(p) >= 2)) and p not in out:
                out.append(p)
    return sorted(out, key=len, reverse=True)[:2]


async def _find_named(query, fetch, texts_of, key_of, kind, *, keep: str = "best") -> tuple[list[dict], int | None]:
    """The rows a substring route holds for ``query``, ranked by the shared ladder.

    ``fetch(term)`` reads the route for one substring; ``texts_of(row)`` are the names and codes
    a row is known by. Returns (rows, rung): the rows at the best rung any row reaches
    (``keep="best"``), or for a filter over many rows on one name (``keep="filter"``, the orders
    on an asset) every row at rungs 0-3. Close spelling (rung 4) only when nothing nearer exists,
    and then only the clearly closest. ([], None) when the phrase names nothing or nothing matches.
    Read paths only: a write never links a record by a close spelling."""
    core = name_match.meaningful(query, kind)
    if not core:
        return [], None
    pool: dict[str, dict] = {}
    asked: set[str] = set()

    async def read(term) -> None:
        t = str(term or "").strip()
        if not t or t.lower() in asked:
            return
        asked.add(t.lower())
        for row in await fetch(t) or []:
            if isinstance(row, dict):
                pool.setdefault(key_of(row), row)

    def ranked() -> tuple[list[dict], int | None]:
        scored = []
        for k, row in pool.items():
            rs = [r for r in (name_match.rung(query, t, kind) for t in texts_of(row) if t) if r is not None]
            if rs:
                scored.append((min(rs), k, row))
        if not scored:
            return [], None
        top = min(r for r, _, _ in scored)
        if keep == "filter" and top <= 3:
            return [row for r, _, row in scored if r <= 3], top
        hits = [(k, row) for r, k, row in scored if r == top]
        if top == 4:
            q = " ".join(core)
            sims = {k: max(name_match.similarity(q, t) for t in texts_of(row) if t) for k, row in hits}
            best = max(sims.values())
            hits = [(k, row) for k, row in hits if sims[k] >= best - name_match.FUZZY_TIE]
        return [row for _, row in hits], top

    # The phrase as typed, cleaned (a possessive, curly quotes), then without kind words and fillers.
    for term in dict.fromkeys([*name_match.phrase_variants(query, kind), name_match.clean(query)]):
        await read(term)
    rows, top = ranked()
    single = len(core) == 1 and (core[0].isalpha() or core[0].isdigit())
    if top != 0 and not (top == 2 and single):
        # Spellings no substring of the phrase reaches: another separator, another word order.
        for term in _anchor_terms(core):
            await read(term)
        rows, top = ranked()
    if top is None or top == 4:
        for frag in name_match.fragments(" ".join(core))[:_MAX_FRAGMENT_READS]:
            await read(frag)
        rows, top = ranked()
    return rows, top


def _names_nothing(typed, what: str) -> dict:
    return {"error": "names_nothing", "asked_for": typed,
            "guidance": "'" + str(typed) + "' names no " + what + " - only words for the kind of record. "
                        "Ask which " + what + " is meant; do not answer for every one."}


def _noted(rows: list[dict], typed, top: int | None) -> list[dict]:
    """A close-spelling match says so on each row, so the answer names the record it read."""
    if top != 4:
        return rows
    note = ("'" + str(typed) + "' is not on the register as written; this is the closest spelling - "
            "say so, and confirm it is the one meant before acting on it.")
    return [dict(r, match_note=note) for r in rows]


def _asset_texts(row: dict) -> list:
    return [row.get("asset_name"), row.get("asset_code"), row.get("serial_number")]


def _asset_key(row: dict) -> str:
    return str(row.get("asset_id") or row.get("asset_code") or id(row))


async def _read_assets(term: str) -> list:
    resp = await _request(
        "GET", settings.wo_management_base_url, "/api/assets",
        service=_SERVICE, timeout=_TIMEOUT,
        # The route reads `q` (a substring of name, code or serial). It read `search` here, which
        # the route ignores, so every search returned the first page of the register unfiltered
        # and "Lift Asset-4471" came back as "not found" (30 Sep 2026).
        params={"q": term, "limit": _CANDIDATE_LIMIT},
    )
    body = resp.json()
    return body if isinstance(body, list) else []


async def find_assets(typed: str) -> tuple[list[dict], int | None]:
    """The caller's assets named by ``typed``, by the shared ladder: (rows, rung). Read only."""
    return await _find_named(typed, _read_assets, _asset_texts, _asset_key, _ASSET_KIND_WORDS)


@tool
async def search_assets(query: str, limit: int = 20) -> list[dict]:
    """Search for assets by name, code, category, or location.

    Returns matching assets with their code, name, category, location, status,
    and make/model. Use this to find the correct asset before raising a work order.

    Args:
        query: Search text — an asset's name, code or serial, however it is typed (word order,
            punctuation, a code without its hyphen, one letter wrong). A name several assets
            share returns all of them. A row carrying `match_note` is a close spelling: say so.
        limit: Maximum results to return (default 20, max 100).
    """
    try:
        if not str(query or "").strip():
            resp = await _request(
                "GET", settings.wo_management_base_url, "/api/assets",
                service=_SERVICE, timeout=_TIMEOUT,
                params={"q": query, "limit": min(limit, 100)},
            )
            return resp.json()
        if not name_match.meaningful(query, _ASSET_KIND_WORDS):
            return [_names_nothing(query, "asset")]
        rows, top = await find_assets(query)
        return _noted(rows[: min(limit, 100)], query, top)
    except Exception as exc:
        return [_err(exc, "search_assets")]


@tool
async def get_asset_details(asset_id: str) -> dict:
    """Get full details of a specific asset by its code or UUID.

    Returns all asset fields including category, make, model, serial number,
    location, installation date, warranty information, and open work order count.
    A code or name several assets share returns `asset_ambiguous` with the candidates: ask
    which one is meant, never pick one.

    Args:
        asset_id: Asset code (e.g. 'MOB-AHU-001'), name, or UUID.
    """
    try:
        note = None
        if not _looks_like_uuid(asset_id):
            # The route reads a UUID only: a code - what the docstring always offered - was a 404.
            if not name_match.meaningful(asset_id, _ASSET_KIND_WORDS):
                return _names_nothing(asset_id, "asset")
            rows, top = await find_assets(asset_id)
            if not rows:
                return {"error": "asset_not_found", "status_code": 404, "asked_for": asset_id,
                        "guidance": "No asset on your register is named or coded '" + str(asset_id) + "'."}
            if len(rows) > 1:
                return {"error": "asset_ambiguous", "asked_for": asset_id,
                        "candidates": [{k: r.get(k) for k in ("asset_id", "asset_code", "asset_name", "building_id")}
                                       for r in rows[:20]],
                        "guidance": "'" + str(asset_id) + "' names " + str(len(rows)) + " assets. Ask which "
                                    "one is meant (by code or building); do not pick one."}
            note = _noted(rows, asset_id, top)[0].get("match_note")
            asset_id = str(rows[0].get("asset_id"))
        resp = await _request(
            "GET", settings.wo_management_base_url, f"/api/assets/{asset_id}",
            service=_SERVICE, timeout=_TIMEOUT,
        )
        out = resp.json()
        if note and isinstance(out, dict):
            out["match_note"] = note
        return out
    except Exception as exc:
        return _err(exc, "get_asset")


@tool
async def search_locations(query: str | None = None) -> list[dict]:
    """List or search facility locations available for work orders.

    Returns locations with their codes and full names. Use this to find the
    correct location value before creating a work order.

    Args:
        query: Optional search text to filter locations by name (omit for full list) - found
            however it is typed; a name several locations share returns all of them.
    """
    params: dict[str, Any] = {}

    async def _read(term: str) -> list:
        resp = await _request(
            "GET", settings.wo_management_base_url, "/api/locations",
            service=_SERVICE, timeout=_TIMEOUT, params={"q": term, "limit": _CANDIDATE_LIMIT},
        )
        body = resp.json()
        return body if isinstance(body, list) else []

    try:
        if query and str(query).strip():
            # The route's name filter is `q` (`search` was ignored, as on /api/assets); its rows
            # are ranked by the shared ladder rather than taken as a substring (29 Oct 2026).
            if not name_match.meaningful(query, _LOCATION_KIND_WORDS):
                return [_names_nothing(query, "location")]
            rows, top = await _find_named(
                query, _read,
                lambda r: [r.get("name"), " ".join(str(x) for x in (r.get("building"), r.get("name")) if x)],
                lambda r: str(r.get("location_id") or id(r)), _LOCATION_KIND_WORDS)
            rows = _noted(rows, query, top)
            if not rows:
                # 24 Nov 2026 (Q15): a question naming a building ("Colmore Lantern") sent this
                # tool, and plenum_cafm.locations has 0 rows for every building on this
                # portfolio - so the bare [] it returned read as "this building is not in the
                # records," when the building plainly is (it is in plenum_cafm.buildings). A
                # location is a sub-area INSIDE a building (a plant room, a riser), never the
                # building itself. Said so, rather than leaving a plain [], so the model tries
                # the building directly instead of telling the user it is missing.
                return [{"error": "zero_results", "asked_for": query,
                        "guidance": "No location record matches '" + str(query) + "'. Locations are "
                                    "sub-areas inside a building (a plant room, a riser), never the "
                                    "building itself, and this register holds none on this portfolio. "
                                    "This does NOT mean '" + str(query) + "' is missing from the "
                                    "records - look it up as a building directly instead, by its own "
                                    "name or code."}]
            return rows
        resp = await _request(
            "GET", settings.wo_management_base_url, "/api/locations",
            service=_SERVICE, timeout=_TIMEOUT, params=params,
        )
        return resp.json()
    except Exception as exc:
        return [_err(exc, "search_locations")]


@tool
async def find_ppm_schedules(
    asset_id: str | None = None,
    overdue_only: bool = False,
) -> list[dict]:
    """Find Planned Preventive Maintenance schedules, optionally for a specific asset.

    Returns PPM schedules with their frequency, next due date, and last completion.
    Use this to identify which assets have upcoming or overdue maintenance.

    Args:
        asset_id: Filter to schedules for a specific asset (optional).
        overdue_only: If True, return only overdue schedules (default False).
    """
    params: dict[str, Any] = {}
    if asset_id:
        params["asset_id"] = asset_id
    if overdue_only:
        params["overdue_only"] = "true"

    try:
        resp = await _request(
            "GET", settings.wo_management_base_url, "/api/ppm/schedules",
            service=_SERVICE, timeout=_TIMEOUT, params=params,
        )
        return resp.json()
    except Exception as exc:
        return [_err(exc, "find_ppm")]


@tool
async def get_dashboard_stats() -> dict:
    """Get aggregate work order statistics for the dashboard.

    Returns counts by status and priority, recent activity, overdue work orders,
    and asset health summary. Use this to answer high-level questions about the
    current state of maintenance operations.
    """
    try:
        resp = await _request(
            "GET", settings.wo_management_base_url, "/api/dashboard/stats",
            service=_SERVICE, timeout=_TIMEOUT,
        )
        return resp.json()
    except Exception as exc:
        return _err(exc, "dashboard")


# ── The Maintenance page, which the agent could not reach ────────────────────────────────
#
# svc-work-order-management serves /decisions, /inspection-intelligence, /ppm/contracts,
# /overview and eight more under /api/maintenance, and the Maintenance page renders all of
# them. None had a tool, so the questions printed as chips on that page — "which decisions are
# statutory?", "which recommendations were never converted to orders?", "which PPM contracts
# are behind plan?" — could not be answered from the chat beside them.


async def _maintenance_building(building_id, *, use_thread: bool = False) -> tuple[str | None, dict | None]:
    """The building a Maintenance read is for: (building_id, problem), at most one set.

    A building's NAME passed where its id goes ("JASMEET") reached the route as an id, which it
    cannot read; it goes through the shared building resolver instead. A follow-up with no building
    named takes the thread's (agents/thread_scope.py) — and when that name does not resolve
    (ambiguous, or on no record) the resolver's refusal is the answer. It was dropped, and the
    whole portfolio came back as if it were that building's (29 Oct 2026)."""
    from .energy_intelligence_agent import _resolve_building

    if building_id and not _looks_like_uuid(building_id):
        return await _resolve_building(str(building_id), None)
    if building_id or not use_thread:
        return (str(building_id) if building_id else None), None
    from .thread_scope import scope_building
    name, bid = scope_building()
    if name or bid:
        return await _resolve_building(name, bid)
    return None, None


def _today() -> date:
    return date.today()


def _decision_dates_note(decisions: list[dict[str, Any]]) -> str:
    """When the listed decisions fall due against the current month. The list is what is open now,
    never filtered by date, so a question that names a period is answered from these counts: "none
    falls due this month; six were due in September and October" - not "six this month"."""
    today = _today()
    month = today.strftime("%B %Y")
    first = today.replace(day=1)
    nxt = (first + timedelta(days=32)).replace(day=1)
    within = before = later = undated = 0
    for d in decisions:
        raw = str((d or {}).get("due") or "")[:10]
        try:
            due = date.fromisoformat(raw)
        except ValueError:
            undated += 1
            continue
        if due < first:
            before += 1
        elif due < nxt:
            within += 1
        else:
            later += 1
    parts = [f"{within} due in {month}", f"{before} due before {month} (overdue)", f"{later} due later"]
    if undated:
        parts.append(f"{undated} with no due date")
    return ("These are the decisions open now; the list is not filtered by date. Of the "
            f"{len(decisions)} listed: " + ", ".join(parts) + ". If the question names a period, say "
            "how many fall in it from these counts; never call the whole list that period's.")


#: The states and modules as the decisions route spells them. It compares them exactly, so a plan's
#: "blocked" was a 422 and its "compliance" an empty list, read as "there are none" (25 Nov 2026).
_DECISION_STATES = ("Blocked", "Deviation", "Awaiting approval", "To raise")
_DECISION_SOURCES = ("Compliance", "Vendors", "Assets", "Energy", "Maintenance")
#: The most decisions the route returns in one read (its Query le=500).
_DECISIONS_READ_MAX = 500


def _decision_label(value: Any, labels: tuple[str, ...]) -> str | None:
    """``value`` as the route spells it, however it was written ("awaiting_approval", "vendor");
    None when it is none of ``labels``."""
    key = re.sub(r"[^a-z]+", "", str(value).lower()).rstrip("s")
    for label in labels:
        if key and key == re.sub(r"[^a-z]+", "", label.lower()).rstrip("s"):
            return label
    return None


def _group_decisions(rows: list[dict[str, Any]], by: str, limit: int) -> list[dict[str, Any]] | None:
    """The narrowed decisions cut as the route cuts them (services/maintenance.py _group), so a group
    counts only what survived the narrowing."""
    if by not in ("state", "source", "building", "vendor"):
        return None
    unlabelled = {"building": "No building", "vendor": "Unassigned",
                  "source": "Unattributed", "state": "No state"}[by]
    buckets: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        buckets.setdefault(str(r.get(by) or unlabelled), []).append(r)
    out = []
    for key, items in buckets.items():
        costs = [d["estimated_cost"] for d in items if d.get("estimated_cost") is not None]
        out.append({
            "key": key, "count": len(items),
            "blocked": sum(1 for d in items if d.get("state") == "Blocked"),
            "to_raise": sum(1 for d in items if d.get("state") == "To raise"),
            "deviating": sum(1 for d in items if d.get("state") == "Deviation"),
            "awaiting_approval": sum(1 for d in items if d.get("state") == "Awaiting approval"),
            "estimated_cost": round(sum(costs), 2) if costs else None, "priced": len(costs),
            "decisions": items[:limit],
        })
    order = {s: i for i, s in enumerate(_DECISION_STATES)}
    out.sort(key=(lambda g: order.get(g["key"], 9)) if by == "state" else (lambda g: (-g["count"], g["key"])))
    return out


def _narrow_to_statutory(out: dict[str, Any], want: bool, limit: int) -> dict[str, Any]:
    """The decisions read, cut to those a certificate does (or does not) make statutory.

    The route marks every row it returns `statutory` but cannot filter on it, so "which decisions
    are statutory" listed all of them: 49 of 49, every day from 16 to 23 Nov, and the plan's verify
    step failed on it (25 Nov 2026). The read is made as wide as the route allows and cut here;
    count, matched and groups are the cut's, `total` stays every decision in scope."""
    read = [d for d in out.get("decisions") or [] if isinstance(d, dict)]
    kept = [d for d in read if bool(d.get("statutory")) is want]
    matched = out.get("matched")
    unread = max(matched - len(read), 0) if isinstance(matched, int) else 0
    out["decisions"] = kept[:limit]
    out["count"] = len(out["decisions"])
    out["matched"] = len(kept)
    out["filtered"] = True
    out["statutory_filter"] = want
    if out.get("group_by"):
        out["groups"] = _group_decisions(kept, str(out["group_by"]), limit)
    what = "statutory" if want else "not statutory"
    out["statutory_note"] = (
        f"{len(kept)} of the {len(read)} decisions read are {what}"
        + (f"; {unread} more in scope were not read, so {len(kept)} is a floor" if unread else "")
        + ". by_state and by_source still count every decision in scope, statutory or not.")
    return out


@tool
async def list_maintenance_decisions(
    building_id: str | None = None,
    state: str | None = None,
    source: str | None = None,
    group_by: str | None = None,
    limit: int = 200,
    statutory: bool | None = None,
) -> dict:
    """D — The decisions a property manager owes, with what each is waiting on.

    Work orders here are not raised by an operative: they ARRIVE from triggers — a vendor
    blocked, a certificate expiring, an asset flagged, an anomaly priced — and wait for a
    decision. Use this for "what needs my decision", "what is blocked", "which decisions are
    statutory".

    `state` is one of **Blocked**, **Deviation**, **Awaiting approval**, **To raise**, and they
    are four different situations that must not be reported as one backlog:

        Blocked            cannot proceed until a vendor or certificate is fixed
        To raise           another module says an order should exist and none does —
                           `work_order` is NULL on these; they are not yet work orders
        Awaiting approval  drafted, waiting on a person
        Deviation          a live order drifting off SLA or certificate

    `source` says which module triggered it: Compliance, Vendors, Assets, Energy, Maintenance.

    `statutory=True` lists only the decisions a certificate makes statutory (each row's
    `statutory`, with the certificate behind it) — the answer to "which decisions are
    statutory"; `statutory=False` the others. It combines with state and source.

    `group_by` accepts state, source, building or vendor, each group carrying its own count and
    cost — use it rather than counting a list yourself.

    A "To raise" row has no work order yet. Never report it as an order that exists, and never
    fold its estimate into a figure for committed spend.
    """
    try:
        if state and not _decision_label(state, _DECISION_STATES):
            return {"ok": False, "error": f"state {state!r} is none of the four: "
                    + ", ".join(_DECISION_STATES) + ". Pass one of them, or no state for all."}
        if source and not _decision_label(source, _DECISION_SOURCES):
            return {"ok": False, "error": f"source {source!r} is none of the modules: "
                    + ", ".join(_DECISION_SOURCES) + ". Pass one of them, or no source for all."}
        building_id, problem = await _maintenance_building(building_id, use_thread=True)
        if problem:
            return problem
        # statutory is cut here from what the route returns, so read as many as it allows.
        params: dict[str, Any] = {"limit": _DECISIONS_READ_MAX if statutory is not None else limit}
        for k, v in (("building_id", building_id),
                     ("state", state and _decision_label(state, _DECISION_STATES)),
                     ("source", source and _decision_label(source, _DECISION_SOURCES)),
                     ("group_by", group_by)):
            if v:
                params[k] = v
        resp = await _request("GET", settings.wo_management_base_url, "/api/maintenance/decisions",
                              service=_SERVICE, timeout=_TIMEOUT, params=params)
        out = resp.json()
        if isinstance(out, dict) and statutory is not None:
            out = _narrow_to_statutory(out, bool(statutory), limit)
        if isinstance(out, dict):
            # What the list covers, said in the result (2 Nov 2026): it was read for the whole
            # portfolio under a one-building answer, and its open items called "this month's".
            out["scope"] = "one building" if building_id else "every building in the company"
            out["dates_note"] = _decision_dates_note(out.get("decisions") or [])
        return out
    except Exception as exc:
        return _err(exc, "list_maintenance_decisions")


@tool
async def get_inspection_intelligence(building_id: str | None = None) -> dict:
    """D — What the inspection reports say TOGETHER, not one file at a time.

    Every report attached to a completed order, read as a corpus with the warranty documents.
    Use for "which recommendations were never converted to orders", "what is under warranty",
    "which reports confirm the energy anomalies", "which assets are in the worst condition".

    The panel answers across all of them — a recommendation an inspector wrote in June that
    never became an order, an anomaly the energy engine detected in September that a report
    named in July, a finding on a part still under warranty and therefore claimable.

    It also returns `unanswerable`: questions the corpus cannot settle. Report those as
    unanswerable rather than silently answering the ones that remain — "we looked and there are
    none" and "we could not look" are different claims, and the second is the one that needs a
    person.
    """
    try:
        building_id, problem = await _maintenance_building(building_id)
        if problem:
            return problem
        params = {"building_id": building_id} if building_id else None
        resp = await _request("GET", settings.wo_management_base_url, "/api/maintenance/inspection-intelligence",
                              service=_SERVICE, timeout=_TIMEOUT, params=params)
        return resp.json()
    except Exception as exc:
        return _err(exc, "get_inspection_intelligence")


@tool
async def get_ppm_contracts(building_id: str | None = None) -> dict:
    """D — Planned maintenance against plan, per contract.

    Visits done against visits planned, missed, late, reports on file, deferrals, the next
    visit and a state (behind plan / watch / to plan). Use for CONTRACT-level questions: "which
    PPM contracts are behind plan", "which vendor files the fewest reports", "how is Apex doing
    against its PPM plan". It has no per-visit rows: for WHICH visits were missed or deferred,
    on which asset, when - "show the PPM visits missed this year with the asset and vendor" -
    use answer_from_records, which reads the visits themselves.

    **A visit without a report counts as done but UNVERIFIED.** That distinction is the point of
    the reports column: 12 of 12 visits with 10 of 12 reports is not a contract in good standing,
    it is two visits nobody can evidence. Always give visits and reports together — a percentage
    to plan on its own hides it.

    A contract at `blocked` is blocked for a reason that lives in compliance (an accreditation
    lapse), and its missed visits accrue while it stays that way.
    """
    try:
        building_id, problem = await _maintenance_building(building_id)
        if problem:
            return problem
        params = {"building_id": building_id} if building_id else None
        resp = await _request("GET", settings.wo_management_base_url, "/api/maintenance/ppm/contracts",
                              service=_SERVICE, timeout=_TIMEOUT, params=params)
        return resp.json()
    except Exception as exc:
        return _err(exc, "get_ppm_contracts")


@tool
async def get_maintenance_overview(building_id: str | None = None) -> dict:
    """D — The Maintenance page tiles: decisions owed, how many are statutory, recommendations
    never converted, and PPM to plan.

    The summary to open with when a question is about the state of maintenance generally rather
    than one order. Follow it with `list_maintenance_decisions` for what to do next.
    """
    try:
        building_id, problem = await _maintenance_building(building_id)
        if problem:
            return problem
        params = {"building_id": building_id} if building_id else None
        resp = await _request("GET", settings.wo_management_base_url, "/api/maintenance/overview",
                              service=_SERVICE, timeout=_TIMEOUT, params=params)
        return resp.json()
    except Exception as exc:
        return _err(exc, "get_maintenance_overview")


# ── Which of these tools a sub-agent may hold ─────────────────────────────────────────────
#
# The Maintenance page's questions can now be answered by a direct engine (PHASE2_ENGINE_TOOLS
# in the orchestrator) rather than through the general loop. That engine runs without a
# checkpointer, so it must never hold a tool that interrupts for approval or writes a record:
# a "raise me an order" reaching it would die on the first gate. READ tools only, here.
from .ontology_qa import answer_from_records  # noqa: E402 - the record-question engine
from .cost_savings_agent import get_cost_savings  # noqa: E402 - the cost-saving read

from .document_search_tool import search_documents  # noqa: E402 - what the linked documents say
from .thread_scope import replacement_candidates, work_order_blockers  # noqa: E402 - two joined reads
from .maintenance_reads import ppm_schedule, warranty_schedule, work_order_turnaround  # noqa: E402 - three aggregates

@tool
async def vendor_work_orders_at_building(vendor: str, building: str) -> dict:
    """A vendor's record at ONE building: its work orders there, by status, how many met and breached
    the response SLA (scored per order against its contract terms or the platform default), the
    completion SLA, any open order past its due time, first-fix and recalls.

    USE THIS for "how has <vendor> been performing at <building>", "<vendor>'s SLA at <building>".
    The vendor scorecard is company-wide; this is the building's own evidence. Names are matched
    however typed, within the asking company.
    """
    from . import wo_sla

    return await wo_sla.vendor_at_building(vendor, building)


MAINTENANCE_READ_TOOLS = [
    search_documents,
    vendor_work_orders_at_building,
    answer_from_records,
    get_cost_savings,
    work_order_blockers,
    replacement_candidates,
    work_order_turnaround,
    ppm_schedule,
    warranty_schedule,
    get_maintenance_overview,
    list_maintenance_decisions,
    get_inspection_intelligence,
    get_ppm_contracts,
    list_work_orders,
    get_work_order,
    get_work_order_history,
    get_work_order_status_track,
    get_approval_chain,
    find_ppm_schedules,
    get_dashboard_stats,
    search_assets,
    get_asset_details,
    search_locations,
]

#: Everything the general loop's wo_engine sub-agent holds — the reads above plus the intake,
#: approval and transition tools that need the loop's gates. Measured 17 Sep 2026: the runner
#: built this list by hand and the four Maintenance-page tools were never added to it, so a
#: question routed to wo_engine reached a sub-agent that could not call list_maintenance_decisions.
WO_ENGINE_SUBAGENT_TOOLS = [
    *MAINTENANCE_READ_TOOLS,
    suggest_approval_chain, request_approval_chain, send_approval_request_email,
    customize_approval_chain, respond_to_approval_step,
    prepare_intelligent_work_order, confirm_intelligent_work_order_creation,
    create_intelligent_work_order, trigger_ppm_work_order, process_email_work_order,
    create_work_order, update_work_order, transition_work_order, approve_work_order,
    close_work_order,
]


# These lists hold tools the orchestrator's main list leaves out, so they are guarded here,
# where they are defined: each refuses to run for a caller whose pages do not own it
# (agents/page_access.py).
from . import page_access as _page_access  # noqa: E402

_page_access.guard_tools([*MAINTENANCE_READ_TOOLS, *WO_ENGINE_SUBAGENT_TOOLS])
