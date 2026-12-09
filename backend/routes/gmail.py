"""Gmail feature endpoints — real code paths, honest authorization handling."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Account, AutomationRule
from ..services import gmail_service
from ..services.rules_engine import evaluate_rules
from .auth import get_role, require

router = APIRouter(prefix="/api/gmail", tags=["gmail"])


def _account(db, account_id: int) -> Account:
    acc = db.query(Account).filter(Account.id == account_id).first()
    if not acc:
        raise HTTPException(404, "Account not found")
    return acc


def _honest(result: dict):
    if result.get("status") == "authorization_required":
        raise HTTPException(401, "authorization_required: this account has no OAuth token. Owner must authorize on Google's consent screen.")
    return result


@router.get("/{account_id}/inbox")
def inbox(account_id: int, q: str = "", db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    try:
        return gmail_service.list_messages(_account(db, account_id), query=q)
    except gmail_service.AuthorizationRequired as exc:
        raise HTTPException(401, str(exc))


@router.get("/{account_id}/search")
def search(account_id: int, sender: str = "", subject: str = "", keyword: str = "",
            unread_only: bool = False, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    try:
        return gmail_service.search_messages(_account(db, account_id), sender=sender or None,
                                             subject=subject or None, keyword=keyword or None,
                                             unread_only=unread_only)
    except gmail_service.AuthorizationRequired as exc:
        raise HTTPException(401, str(exc))


@router.get("/{account_id}/monitor")
def monitor(account_id: int, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """New-email monitoring. No token -> 401 authorization_required, NOT '0 new'."""
    require("gmail", ctx)
    try:
        return gmail_service.monitor_new(_account(db, account_id))
    except gmail_service.AuthorizationRequired as exc:
        raise HTTPException(401, str(exc))


@router.post("/{account_id}/labels")
def create_label(account_id: int, name: str, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("gmail", ctx)
    try:
        return gmail_service.create_label(_account(db, account_id), name)
    except gmail_service.AuthorizationRequired as exc:
        raise HTTPException(401, str(exc))


@router.post("/{account_id}/archive")
def archive(account_id: int, message_ids: list[str], preview_only: bool = True,
            db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Archive defaults to preview_only=True — destructive actions are preview-first."""
    require("gmail", ctx)
    try:
        return gmail_service.archive_messages(_account(db, account_id), message_ids, preview_only=preview_only)
    except gmail_service.AuthorizationRequired as exc:
        raise HTTPException(401, str(exc))


@router.get("/rules")
def list_rules(db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("rules", ctx)
    rules = db.query(AutomationRule).all()
    return [{"id": r.id, "name": r.name, "rule_type": r.rule_type, "sender": r.sender,
             "subject_contains": r.subject_contains, "target_label": r.target_label,
             "enabled": r.enabled, "never_delete_important": r.never_delete_important} for r in rules]


@router.post("/rules")
def create_rule(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    require("rules", ctx)
    if payload.get("rule_type") not in ("sender_to_label", "subject_filter", "newsletter_archive"):
        raise HTTPException(400, "rule_type must be sender_to_label, subject_filter or newsletter_archive")
    rule = AutomationRule(name=payload["name"], rule_type=payload["rule_type"],
                          sender=payload.get("sender"), subject_contains=payload.get("subject_contains"),
                          target_label=payload.get("target_label"),
                          enabled=payload.get("enabled", True), never_delete_important=True)
    db.add(rule)
    db.commit()
    return {"id": rule.id, "name": rule.name}


@router.post("/rules/evaluate")
def evaluate(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Evaluate rules against supplied message metadata (no Gmail call).
    Body: {"messages": [...], "test_mode": true}
    New rules run in Test Mode first (test_mode=true, the default here):
    actions are proposed only. Pass test_mode=false explicitly, after the
    owner reviewed the preview, to execute."""
    require("rules", ctx)
    from ..models import Exclusion, ProcessedMessage
    rules = db.query(AutomationRule).all()
    exclusions = [e.pattern for e in db.query(Exclusion).all()]
    processed = {(p.gmail_message_id, p.rule_id) for p in db.query(ProcessedMessage).all()}
    test_mode = payload.get("test_mode", True)
    actions = evaluate_rules(rules, payload.get("messages", []), exclusions=exclusions,
                             test_mode=test_mode, already_processed=processed)
    return {"test_mode": test_mode,
            "actions": [{"message": a["message"], "rule": a["rule"], "action": a["action"],
                         "target_label": a["target_label"], "test_mode": a["test_mode"]} for a in actions]}


@router.post("/exclusions")
def add_exclusion(payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Add a sender/subject to the exclusion list — never auto-archived."""
    require("rules", ctx)
    from ..models import Exclusion
    row = Exclusion(pattern=payload["pattern"], kind=payload.get("kind", "sender"),
                    reason=payload.get("reason"))
    db.add(row)
    db.commit()
    return {"id": row.id, "pattern": row.pattern, "kind": row.kind}


@router.post("/{account_id}/delete-request")
def delete_request(account_id: int, payload: dict, db: Session = Depends(get_db), ctx: dict = Depends(get_role)):
    """Destructive actions need separate explicit approval. This endpoint
    only RECORDS the request (pending_approval) — it never deletes anything.
    An owner must approve it separately before any delete is executed."""
    require("gmail", ctx)
    if ctx["role"] != "owner":
        from fastapi import HTTPException
        raise HTTPException(403, "Delete requests need the owner role.")
    from ..models import ActivityLog
    acc = _account(db, account_id)
    db.add(ActivityLog(actor=ctx["actor"], actor_role=ctx["role"], action="delete_requested_pending_approval",
                       account_email=acc.email, detail=str(payload.get("message_ids", []))[:500]))
    db.commit()
    return {"status": "pending_approval", "account": acc.email,
            "note": "Nothing was deleted. An owner approval step must run before any delete."}
