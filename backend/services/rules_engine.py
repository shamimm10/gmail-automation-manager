"""Automation rules engine — pure, testable, no Gmail calls.

Rules supported in Phase 1-2:
- sender_to_label:   From == sender            -> apply target_label
- subject_filter:    subject contains text     -> apply target_label
- newsletter_archive: sender/subject matches   -> archive (preview first)

Safety invariants (do not weaken):
- never_delete_important is always True in practice: no rule deletes mail,
  and a message flagged important is never archived by a rule.
- Rules only propose actions; the Gmail service executes them, and only
  after a preview when the action is archival.
"""


def match_rule(rule, message: dict) -> bool:
    """message: {'from': str, 'subject': str, 'is_important': bool}"""
    if not rule.enabled:
        return False
    sender = (message.get("from") or "").lower()
    subject = (message.get("subject") or "").lower()
    if rule.rule_type == "sender_to_label":
        return bool(rule.sender) and rule.sender.lower() in sender
    if rule.rule_type == "subject_filter":
        return bool(rule.subject_contains) and rule.subject_contains.lower() in subject
    if rule.rule_type == "newsletter_archive":
        hay = sender + " " + subject
        needle = (rule.sender or rule.subject_contains or "newsletter").lower()
        return needle in hay
    return False


def evaluate_rules(rules, messages: list[dict], exclusions: list | None = None,
                   test_mode: bool = False, already_processed: set | None = None) -> list[dict]:
    """Return proposed actions: {message, rule, action, target_label, test_mode}.

    Safety invariants (do not weaken):
    - Important messages are never proposed for archiving.
    - Excluded senders/subjects (exclusion list) are never archived.
    - Already-processed (message_id, rule_id) pairs are skipped (A1 dedup).
    - test_mode=True: new rules run in Test Mode first — actions are proposed
      only, nothing is executed. The caller must pass test_mode=False explicitly
      to execute, after the owner reviewed the preview.
    """
    exclusions = exclusions or []
    already_processed = already_processed or set()
    actions = []
    for msg in messages:
        sender = (msg.get("from") or "").lower()
        subject = (msg.get("subject") or "").lower()
        if any(e.lower() in sender or e.lower() in subject for e in exclusions):
            continue
        for rule in rules:
            if (msg.get("id"), getattr(rule, "id", None)) in already_processed:
                continue  # A1: never re-process the same email with the same rule
            if not match_rule(rule, msg):
                continue
            if rule.rule_type == "newsletter_archive":
                if msg.get("is_important"):
                    continue
                actions.append({"message": msg, "rule": rule.name, "action": "archive",
                                "target_label": None, "test_mode": test_mode})
            else:
                actions.append({"message": msg, "rule": rule.name, "action": "apply_label",
                                "target_label": rule.target_label, "test_mode": test_mode})
    return actions
