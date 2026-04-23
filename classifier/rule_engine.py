import re
from classifier.categories import Category


PROTECTED_PATTERNS: list[tuple[str, Category, float, str]] = [
    (r"(chase|wellsfargo|citi|barclays|hsbc|amex|paypal|stripe|revolut|monzo|bank)", Category.TRANSACTIONAL_IMPORTANT, 0.95, "Banking/payment domain"),
    (r"\.(edu|gov|ac\.uk|mil)$", Category.WORK_SCHOOL_IMPORTANT, 0.92, "Academic or government domain"),
    (r"(linkedin|greenhouse|lever|workday|taleo|smartrecruiters|ashbyhq)", Category.WORK_SCHOOL_IMPORTANT, 0.90, "Job platform"),
    (r"(booking\.com|expedia|airbnb|hotels\.com|united\.com|delta\.com|ryanair|easyjet)", Category.TRANSACTIONAL_IMPORTANT, 0.90, "Travel booking platform"),
    (r"(irs\.gov|hmrc\.gov|gov\.uk)", Category.TRANSACTIONAL_IMPORTANT, 0.98, "Government tax/legal"),
    (r"(amazon\.|apple\.com|google\.com|microsoft\.com)", Category.TRANSACTIONAL_IMPORTANT, 0.90, "Major platform receipts/security"),
]

SECURITY_SUBJECT_RE = re.compile(
    r"verification code|OTP|one.time (password|code)|password reset|"
    r"security alert|two.factor|2fa|sign.?in attempt|login attempt|"
    r"authenticat|new device|account access",
    re.IGNORECASE,
)

RECEIPT_SUBJECT_RE = re.compile(
    r"your (order|receipt|invoice|booking|shipment|delivery|reservation|payment|subscription|purchase)|"
    r"order (confirmed|confirmation|shipped|delivered)|"
    r"payment (received|confirmed|due|failed)|"
    r"invoice #|receipt #|booking confirmation|your ticket",
    re.IGNORECASE,
)

MARKETING_SUBJECT_RE = re.compile(
    r"\d+% off|sale ends|limited time|flash sale|exclusive (offer|deal)|"
    r"don't miss|last chance|early access|special offer|members only|"
    r"today only|hurry|ends (tonight|soon)|biggest sale",
    re.IGNORECASE,
)

SPAM_SUBJECT_RE = re.compile(
    r"(you('ve)? won|winner|congratulations.*prize|click here to claim|"
    r"act now.*urgent|make money|work from home|guaranteed income|"
    r"inheritance|nigerian prince|lottery)",
    re.IGNORECASE,
)

NEWSLETTER_SIGNAL_WEIGHTS = {
    "has_unsubscribe": 0.55,
    "has_list_id": 0.25,
    "is_bulk": 0.15,
    "is_noreply": 0.05,
}


def classify_by_rules(sender: dict, subjects: list[str]) -> dict | None:
    domain = sender.get("sender_domain", "").lower()
    email = sender.get("sender_email", "").lower()

    # 1. Protected domain — highest priority
    for pattern, category, confidence, reason in PROTECTED_PATTERNS:
        if re.search(pattern, domain) or re.search(pattern, email):
            return _result(category, confidence, "rules", False, f"Protected sender: {reason}")

    # 2. Security / OTP subjects
    security_matches = [s for s in subjects if SECURITY_SUBJECT_RE.search(s)]
    if security_matches:
        return _result(Category.TRANSACTIONAL_IMPORTANT, 0.93, "rules", False, "Security/verification email detected")

    # 3. Receipt / order subjects (majority threshold)
    receipt_matches = [s for s in subjects if RECEIPT_SUBJECT_RE.search(s)]
    if subjects and len(receipt_matches) / len(subjects) > 0.4:
        return _result(Category.TRANSACTIONAL_IMPORTANT, 0.88, "rules", False, "Majority of subjects are receipts/orders")

    # 4. Newsletter/bulk scoring
    score = 0.0
    if sender.get("has_unsubscribe"):
        score += NEWSLETTER_SIGNAL_WEIGHTS["has_unsubscribe"]
    if sender.get("list_id"):
        score += NEWSLETTER_SIGNAL_WEIGHTS["has_list_id"]
    if sender.get("is_bulk"):
        score += NEWSLETTER_SIGNAL_WEIGHTS["is_bulk"]
    if _is_noreply(email):
        score += NEWSLETTER_SIGNAL_WEIGHTS["is_noreply"]

    marketing_matches = [s for s in subjects if MARKETING_SUBJECT_RE.search(s)]

    if score >= 0.70 and marketing_matches:
        return _result(Category.PROMOTION_MARKETING, round(score, 2), "rules", True, "Strong marketing signals + promotional subjects")
    if score >= 0.55:
        return _result(Category.NEWSLETTER, round(score, 2), "rules", True, "Bulk/list email signals detected")

    # 5. Spam
    spam_matches = [s for s in subjects if SPAM_SUBJECT_RE.search(s)]
    if subjects and len(spam_matches) / len(subjects) > 0.5:
        return _result(Category.SPAM_SUSPICIOUS, 0.80, "rules", True, "Spam pattern subjects detected")

    return None  # Ambiguous — needs LLM


def _is_noreply(email: str) -> bool:
    local = email.split("@")[0] if "@" in email else email
    return bool(re.match(r"(no.?reply|noreply|do.?not.?reply|mailer.?daemon)", local, re.IGNORECASE))


def _result(category: Category, confidence: float, source: str, is_low_value: bool, explanation: str) -> dict:
    return {
        "category": category.value,
        "confidence": confidence,
        "classification_source": source,
        "is_low_value": is_low_value,
        "explanation": explanation,
    }
