from enum import StrEnum


class Flag(StrEnum):
    normal = "normal"
    low = "low"
    high = "high"
    critical = "critical"
    unknown = "unknown"


class ReportStatus(StrEnum):
    uploaded = "uploaded"
    parsed = "parsed"
    needs_review = "needs_review"
    parse_failed = "parse_failed"
    call_scheduled = "call_scheduled"
    called = "called"
    closed = "closed"


class CallStatus(StrEnum):
    scheduled = "scheduled"
    ringing = "ringing"
    in_progress = "in_progress"
    completed = "completed"
    no_answer = "no_answer"
    failed = "failed"
    escalated = "escalated"
    cancelled = "cancelled"


class ActionType(StrEnum):
    book_retest = "book_retest"
    home_collection = "home_collection"
    doctor_callback = "doctor_callback"
    complaint_ticket = "complaint_ticket"
    update_language = "update_language"
    mark_acknowledged = "mark_acknowledged"


class ActionStatus(StrEnum):
    proposed = "proposed"
    approved = "approved"
    executed = "executed"
    rejected = "rejected"


class EscalationReason(StrEnum):
    critical_value = "critical_value"
    asked_for_human = "asked_for_human"
    distress = "distress"
    identity_failed = "identity_failed"
    emergency = "emergency"
    consent_refused = "consent_refused"


class EscalationStatus(StrEnum):
    open = "open"
    resolved = "resolved"


# en-hi is English and Hindi as one setting, so Hinglish works; ml is Malayalam with Manglish the same way
LANGUAGES = ("en-hi", "ta", "ml")
