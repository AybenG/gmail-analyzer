import json
from datetime import datetime, date
from pathlib import Path

_V2_KEYS = ("subjects", "snippets", "list_unsubscribe", "list_unsubscribe_post")


def _serialize(obj):
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")


def write_json_report(senders: list[dict], path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "total_senders_in_report": len(senders),
        "top_senders": [
            {k: v for k, v in s.items() if k not in ("subjects", "snippets")}
            for s in senders
        ],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, default=_serialize)
    print(f"JSON report → {path}")


def write_markdown_report(senders: list[dict], path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    has_v2 = any(s.get("recommended_action") is not None for s in senders)

    lines = [
        "# Gmail Inbox Analysis Report",
        f"Generated: {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}",
        "",
    ]

    # ── Classification summary table ──────────────────────────────────────────
    if has_v2:
        lines += [
            "| # | Sender | Email | Count | Category | Conf | Action | Risk | Unsub |",
            "|---|--------|-------|-------|----------|------|--------|------|-------|",
        ]
        for i, s in enumerate(senders, 1):
            conf = f"{s.get('confidence', 0):.0%}" if s.get("confidence") is not None else "—"
            action = s.get("recommended_action") or "—"
            risk = s.get("risk_level") or "—"
            unsub = "✓" if s.get("has_unsubscribe") else "✗"
            lines.append(
                f"| {i} | {s.get('sender_name') or '—'} | {s['sender_email']} "
                f"| {s['email_count']} | {s.get('category') or '—'} "
                f"| {conf} | {action} | {risk} | {unsub} |"
            )
    else:
        lines += [
            "| # | Sender | Email | Count | Category | Confidence | Unsub | Low Value |",
            "|---|--------|-------|-------|----------|------------|-------|-----------|",
        ]
        for i, s in enumerate(senders, 1):
            unsub = "✓" if s.get("has_unsubscribe") else "✗"
            low_val = "⚠" if s.get("is_low_value") else "—"
            conf = f"{s.get('confidence', 0):.0%}" if s.get("confidence") is not None else "—"
            lines.append(
                f"| {i} | {s.get('sender_name') or '—'} | {s['sender_email']} "
                f"| {s['email_count']} | {s.get('category') or '—'} "
                f"| {conf} | {unsub} | {low_val} |"
            )

    # ── Details section ───────────────────────────────────────────────────────
    lines += ["", "## Details", ""]
    for i, s in enumerate(senders, 1):
        conf_str = f"{s.get('confidence', 0):.0%}" if s.get("confidence") is not None else "—"
        lines += [
            f"### {i}. {s.get('sender_name') or s['sender_email']}",
            f"- **Email:** {s['sender_email']}",
            f"- **Domain:** {s.get('sender_domain') or '—'}",
            f"- **Count:** {s['email_count']} emails",
            f"- **Last seen:** {s['last_seen'].strftime('%Y-%m-%d') if s.get('last_seen') else '—'}",
            f"- **Category:** {s.get('category') or '—'}  (confidence: {conf_str})",
            f"- **Unsubscribe:** {'Yes' if s.get('has_unsubscribe') else 'No'}"
            + (f" [{s.get('unsubscribe_method')}]" if s.get('unsubscribe_method') and s.get('unsubscribe_method') != 'none' else ""),
            f"- **Note:** {s.get('explanation') or '—'}",
        ]
        if has_v2 and s.get("recommended_action"):
            a_conf = f"{s['action_confidence']:.0%}" if s.get("action_confidence") is not None else "—"
            lines += [
                f"- **Recommended action:** `{s['recommended_action']}`  "
                f"(confidence: {a_conf}, risk: {s.get('risk_level', '—')})",
                f"- **Reason:** {s.get('reason') or '—'}",
            ]
            if s.get("label_name"):
                lines.append(f"- **Label:** {s['label_name']}")
        lines.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"Markdown report → {path}")
