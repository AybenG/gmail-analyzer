import json
from classifier.categories import Category
from config.settings import settings

SYSTEM_PROMPT = """
You are an email classification assistant. Classify email senders into categories based on signals.
Be CONSERVATIVE — when in doubt, use 'transactional_important' rather than 'spam_suspicious'.

NEVER classify as spam_suspicious or low_value if the sender matches:
- banking, financial, or payment services
- order confirmations, receipts, invoices
- travel bookings or confirmations
- security alerts, verification codes, 2FA
- university, school, or .edu domains
- job applications, recruiters, HR systems
- government agencies
- calendar invites or system alerts
- work-related communication

Valid categories:
- newsletter
- promotion_marketing
- spam_suspicious
- transactional_important
- personal_human
- work_school_important
- system_automated
- unknown

Return ONLY valid JSON. No explanation outside the JSON.
""".strip()

USER_TEMPLATE = """
Classify this email sender:

Sender name: {sender_name}
Sender email: {sender_email}
Domain: {sender_domain}
Emails in last 90 days: {email_count}
Has List-Unsubscribe header: {has_unsubscribe}
Has List-ID header: {has_list_id}
Is noreply-style address: {is_noreply}
Precedence bulk header: {is_bulk}

Subject samples (up to 5):
{subject_samples}

Snippet samples (up to 3):
{snippet_samples}

Return JSON with exactly this shape:
{{
  "category": "<category>",
  "confidence": <float 0.0-1.0>,
  "is_low_value": <true|false>,
  "explanation": "<one sentence>"
}}
""".strip()

FALLBACK_RESULT = {
    "category": Category.UNKNOWN.value,
    "confidence": 0.0,
    "classification_source": "llm_failed",
    "is_low_value": False,
    "explanation": "LLM classification failed or returned invalid response.",
}


def classify_with_llm(sender: dict, subjects: list[str], snippets: list[str] | None = None) -> dict:
    from fetcher.email_parser import is_noreply

    prompt = USER_TEMPLATE.format(
        sender_name=sender.get("sender_name", ""),
        sender_email=sender.get("sender_email", ""),
        sender_domain=sender.get("sender_domain", ""),
        email_count=sender.get("email_count", 0),
        has_unsubscribe=sender.get("has_unsubscribe", False),
        has_list_id=bool(sender.get("list_id")),
        is_noreply=is_noreply(sender.get("sender_email", "")),
        is_bulk=sender.get("is_bulk", False),
        subject_samples="\n".join(f"- {s}" for s in subjects[:5]) or "(none)",
        snippet_samples="\n".join(f"- {s}" for s in (snippets or [])[:3]) or "(none)",
    )

    try:
        if settings.llm_provider == "anthropic":
            return _call_anthropic(prompt)
        else:
            return _call_openai(prompt)
    except Exception as e:
        print(f"  [LLM] Error for {sender.get('sender_email')}: {e}")
        return FALLBACK_RESULT


def _call_anthropic(prompt: str) -> dict:
    import anthropic
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    response = client.messages.create(
        model=settings.llm_model,
        max_tokens=256,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = response.content[0].text.strip()
    return _parse_and_validate(raw)


def _call_openai(prompt: str) -> dict:
    from openai import OpenAI
    client = OpenAI(api_key=settings.openai_api_key)
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        max_tokens=256,
        response_format={"type": "json_object"},
    )
    raw = response.choices[0].message.content.strip()
    return _parse_and_validate(raw)


def _parse_and_validate(raw: str) -> dict:
    valid_categories = {c.value for c in Category}
    try:
        data = json.loads(raw)
        category = data.get("category", "unknown")
        if category not in valid_categories:
            category = "unknown"
        confidence = float(data.get("confidence", 0.5))
        confidence = max(0.0, min(1.0, confidence))
        return {
            "category": category,
            "confidence": round(confidence, 2),
            "is_low_value": bool(data.get("is_low_value", False)),
            "classification_source": "llm",
            "explanation": str(data.get("explanation", ""))[:300],
        }
    except (json.JSONDecodeError, ValueError, KeyError):
        return FALLBACK_RESULT
