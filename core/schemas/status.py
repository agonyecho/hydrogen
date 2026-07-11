from enum import StrEnum


class AuditStatus(StrEnum):
    PASS = "pass"
    SKIPPED = "skipped"
    FAIL = "fail"


class AuditSeverity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
