from sqlalchemy import func
from sqlalchemy.orm import Session
from storage.models import Email


def build_sender_aggregates(session: Session, top_n: int = 50) -> list[dict]:
    rows = (
        session.query(
            Email.sender_email,
            func.max(Email.sender_name).label("sender_name"),
            func.max(Email.sender_domain).label("sender_domain"),
            func.count(Email.id).label("email_count"),
            func.min(Email.date).label("first_seen"),
            func.max(Email.date).label("last_seen"),
            func.max(Email.has_unsubscribe.cast(int)).label("has_unsubscribe"),
            func.max(Email.list_unsubscribe).label("list_unsubscribe"),
            func.max(Email.list_unsubscribe_post).label("list_unsubscribe_post"),
            func.max(Email.list_id).label("list_id"),
            func.max(Email.is_bulk.cast(int)).label("is_bulk"),
        )
        .group_by(Email.sender_email)
        .order_by(func.count(Email.id).desc())
        .limit(top_n)
        .all()
    )

    result = []
    for row in rows:
        subjects = [
            e.subject
            for e in session.query(Email.subject)
            .filter(Email.sender_email == row.sender_email)
            .limit(10)
            .all()
        ]
        snippets = [
            e.snippet
            for e in session.query(Email.snippet)
            .filter(Email.sender_email == row.sender_email)
            .limit(3)
            .all()
        ]
        result.append({
            "sender_email": row.sender_email,
            "sender_name": row.sender_name or "",
            "sender_domain": row.sender_domain or "",
            "email_count": row.email_count,
            "first_seen": row.first_seen,
            "last_seen": row.last_seen,
            "has_unsubscribe": bool(row.has_unsubscribe),
            "list_unsubscribe": row.list_unsubscribe or "",
            "list_unsubscribe_post": row.list_unsubscribe_post or "",
            "list_id": row.list_id or "",
            "is_bulk": bool(row.is_bulk),
            "subjects": subjects,
            "snippets": snippets,
            # Classification fields — filled by classifier pipeline
            "category": None,
            "confidence": None,
            "is_low_value": None,
            "classification_source": None,
            "explanation": None,
            # V2 action fields — filled by decision engine
            "recommended_action": None,
            "action_confidence": None,
            "risk_level": None,
            "reason": None,
            "requires_confirmation": True,
            "unsubscribe_method": None,
            "unsubscribe_url": None,
            "unsubscribe_mailto": None,
            "label_name": None,
        })

    return result
