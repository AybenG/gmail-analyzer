"""
CLI approval flow for V2 action recommendations.
Presents each recommendation to the user and collects explicit approval.
Returns only the approved subset — the executor never sees rejected items.
"""
import click

_ACTION_COLOR = {"unsubscribe": "green", "archive": "yellow", "label": "cyan"}
_RISK_COLOR = {"low": "green", "medium": "yellow", "high": "red"}


def run_approval_flow(recommendations: list[dict]) -> list[dict]:
    """
    Interactive approval loop.
    Returns list of dicts where user_decision == "approved".
    """
    actionable = [r for r in recommendations if r["recommended_action"] not in ("none", "ignore")]

    if not actionable:
        click.echo("\nNo actionable recommendations — inbox unchanged.")
        return []

    _print_header(actionable)
    mode = _ask_mode()

    if mode == "quit":
        click.echo("Aborted. No actions will be taken.")
        return []

    approved: list[dict] = []

    if mode == "auto_low":
        for rec in actionable:
            if rec["risk_level"] == "low":
                rec["user_decision"] = "approved"
                approved.append(rec)
            else:
                rec["user_decision"] = "skipped"
        click.echo(f"Auto-approved {len(approved)} low-risk action(s). "
                   f"Skipped {len(actionable) - len(approved)} medium/high-risk.")
        return approved

    # Interactive: step through each recommendation
    for i, rec in enumerate(actionable, 1):
        click.echo(f"\n{'─' * 62}")
        _print_rec(i, len(actionable), rec)
        decision = _ask_decision()
        if decision == "quit":
            click.echo("\nStopping review. Remaining senders will be skipped.")
            break
        rec["user_decision"] = "approved" if decision == "approve" else "skipped"
        if decision == "approve":
            approved.append(rec)

    return approved


def _print_header(actionable: list[dict]) -> None:
    counts: dict[str, int] = {}
    risks: dict[str, int] = {}
    for r in actionable:
        counts[r["recommended_action"]] = counts.get(r["recommended_action"], 0) + 1
        risks[r["risk_level"]] = risks.get(r["risk_level"], 0) + 1

    click.echo(f"\n{'=' * 62}")
    click.echo(f"  V2 ACTION RECOMMENDATIONS  —  {len(actionable)} senders")
    click.echo(f"{'=' * 62}")
    action_summary = "  ".join(f"{v}x {k}" for k, v in counts.items() if v)
    risk_summary = "  ".join(
        click.style(f"{v}x {k}", fg=_RISK_COLOR.get(k, "white"))
        for k, v in risks.items() if v
    )
    click.echo(f"  Actions : {action_summary}")
    click.echo(f"  Risk    : {risk_summary}")
    click.echo()


def _print_rec(idx: int, total: int, rec: dict) -> None:
    action = rec["recommended_action"]
    risk = rec["risk_level"]
    click.echo(
        f"[{idx}/{total}] " + click.style(rec["sender"], bold=True)
        + f"  ({rec['category']})"
    )
    click.echo(
        "       Action : "
        + click.style(action.upper(), fg=_ACTION_COLOR.get(action, "white"), bold=True)
        + f"   Confidence: {rec['action_confidence']:.0%}"
        + "   Risk: "
        + click.style(risk.upper(), fg=_RISK_COLOR.get(risk, "white"))
    )
    if rec.get("label_name"):
        click.echo(f"       Label  : {rec['label_name']}")
    unsub_method = rec.get("unsubscribe_method", "none")
    if unsub_method != "none":
        target = rec.get("unsubscribe_url") or rec.get("unsubscribe_mailto") or ""
        click.echo(f"       Unsub  : [{unsub_method}]  {target[:80]}")
    click.echo(f"       Reason : {rec['reason']}")


def _ask_mode() -> str:
    click.echo("Review mode:")
    click.echo("  [1] Interactive  — approve each sender one by one")
    click.echo("  [2] Auto-approve — approve all LOW-risk actions without asking")
    click.echo("  [q] Quit         — exit without taking any action")
    while True:
        choice = click.prompt("Choose", default="1").strip().lower()
        if choice == "1":
            return "interactive"
        if choice == "2":
            return "auto_low"
        if choice in ("q", "quit"):
            return "quit"
        click.echo("  Please enter 1, 2, or q")


def _ask_decision() -> str:
    while True:
        choice = click.prompt("[A]pprove / [S]kip / [Q]uit", default="s").strip().lower()
        if choice in ("a", "approve"):
            return "approve"
        if choice in ("s", "skip"):
            return "skip"
        if choice in ("q", "quit"):
            return "quit"
        click.echo("  Please enter a, s, or q")
