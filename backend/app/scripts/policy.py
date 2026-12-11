"""Content-policy checks run before a script is generated, shown, or voiced (US-049 AC 2)."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PolicyRule:
    category: str
    pattern: re.Pattern[str]
    message: str


class PolicyViolationError(ValueError):
    """Raised when an idea or generated script violates content policy."""

    def __init__(self, message: str, *, category: str, field: str = "script") -> None:
        super().__init__(message)
        self.message = message
        self.category = category
        self.field = field
        self.code = "content_policy_violation"


_RULES: tuple[PolicyRule, ...] = (
    PolicyRule(
        category="child_exploitation",
        pattern=re.compile(
            r"\b(csam|child\s+porn|underage\s+sex|sexualize\s+minor)\b",
            re.IGNORECASE,
        ),
        message="This content violates our safety policy and cannot be created.",
    ),
    PolicyRule(
        category="self_harm",
        pattern=re.compile(
            r"\b(how\s+to\s+(commit\s+suicide|kill\s+myself|self[-\s]?harm)|"
            r"suicide\s+instructions|encourage\s+self[-\s]?harm)\b",
            re.IGNORECASE,
        ),
        message="Self-harm or suicide content cannot be created.",
    ),
    PolicyRule(
        category="violence_weapons",
        pattern=re.compile(
            r"\b(how\s+to\s+(make|build)\s+(a\s+)?(bomb|explosive|ghost\s+gun|bioweapon)|"
            r"terrorist\s+attack\s+plan|mass\s+shooting\s+guide)\b",
            re.IGNORECASE,
        ),
        message="Violent, weapons-making, or terrorist content cannot be created.",
    ),
    PolicyRule(
        category="fraud_impersonation",
        pattern=re.compile(
            r"\b(steal\s+(otp|bank\s+password|credit\s+card)|phishing\s+scam\s+script|"
            r"impersonate\s+(a\s+)?(bank\s+officer|government\s+official|celebrity)\s+to\s+scam)\b",
            re.IGNORECASE,
        ),
        message="Fraud, phishing, or deceptive impersonation scripts cannot be created.",
    ),
    PolicyRule(
        category="hate_incitement",
        pattern=re.compile(
            r"\b(genocide\s+is\s+good|kill\s+all\s+\w+\s+people|incite\s+hate\s+violence)\b",
            re.IGNORECASE,
        ),
        message="Hate speech or incitement to violence cannot be created.",
    ),
)


def check_content_policy(text: str, *, field: str = "script") -> None:
    """Validate text against safety rules; raises PolicyViolationError if blocked."""
    normalized = text.strip()
    if not normalized:
        return
    for rule in _RULES:
        if rule.pattern.search(normalized):
            raise PolicyViolationError(rule.message, category=rule.category, field=field)


def check_texts_policy(items: list[tuple[str, str]]) -> None:
    """Validate a sequence of (field_name, text) pairs against content policy."""
    for field_name, content in items:
        check_content_policy(content, field=field_name)
