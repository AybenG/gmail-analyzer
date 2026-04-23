"""
Append-only audit logger for V2 actions.
Every executed action — including skips and failures — is recorded.
The log is written to output/action_log_<run_id>.json at the end of the run.
"""
import json
from datetime import datetime
from pathlib import Path


class ActionLogger:

    def __init__(self, run_id: str, log_dir: str = "output"):
        self.run_id = run_id
        self._log_dir = Path(log_dir)
        self._entries: list[dict] = []

    def log(
        self,
        sender_email: str,
        action_type: str,
        status: str,           # success | failed | skipped | pending | dry_run
        detail: str = "",
        error: str = "",
        messages_affected: int = 0,
        rule: str = "",        # V3: rule name that triggered this action
        risk_explanation: str = "",  # V3: why this risk level was assigned
    ) -> None:
        entry: dict = {
            "run_id": self.run_id,
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "sender": sender_email,
            "action": action_type,
            "status": status,
            "messages_affected": messages_affected,
        }
        if detail:
            entry["detail"] = detail
        if error:
            entry["error"] = error
        if rule:
            entry["rule"] = rule
        if risk_explanation:
            entry["risk_explanation"] = risk_explanation
        self._entries.append(entry)

    def save(self) -> str:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        path = self._log_dir / f"action_log_{self.run_id}.json"
        payload = {
            "run_id": self.run_id,
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "total_entries": len(self._entries),
            "actions": self._entries,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        return str(path)

    def summary(self) -> dict:
        by_status: dict[str, int] = {}
        by_action: dict[str, int] = {}
        total_messages = 0
        for e in self._entries:
            by_status[e["status"]] = by_status.get(e["status"], 0) + 1
            by_action[e["action"]] = by_action.get(e["action"], 0) + 1
            total_messages += e.get("messages_affected", 0)
        return {
            "total_actions": len(self._entries),
            "messages_affected": total_messages,
            "by_status": by_status,
            "by_action": by_action,
        }
