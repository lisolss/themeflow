from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class TelegramBot:
    bot_token: str
    chat_id: str
    dry_run: bool = False
    timeout: int = 15

    def send(self, text: str) -> dict:
        payload = {"chat_id": self.chat_id, "text": text}
        if self.dry_run:
            return {**payload, "dry_run": True}
        data = json.dumps(payload).encode("utf-8")
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - Telegram API endpoint
            return json.loads(resp.read().decode("utf-8"))

    def send_opportunity(self, report: dict[str, Any]) -> dict:
        """Send a compact incremental opportunity card.

        The ledger/deduplication decision remains outside this transport class;
        this method only renders the already-approved notification payload.
        """
        return self.send(render_opportunity_message(report))


def render_opportunity_message(report: dict[str, Any]) -> str:
    delta = report.get("delta") or []
    if isinstance(delta, dict):
        delta = delta.get("items") or delta.get("change_reason") or []
    if not isinstance(delta, list):
        delta = [delta]
    sources = []
    for item in report.get("evidence_sources") or []:
        if isinstance(item, dict):
            source_id = str(item.get("source_id") or "-")
            tier = str(item.get("source_tier") or "-")
            sources.append(f"{source_id}/{tier}")
        else:
            sources.append(str(item))
    verifications = []
    for item in report.get("next_verification") or []:
        if isinstance(item, dict):
            verifications.append(f"{item.get('verification_id', '-')}: {item.get('claim', '-')}")
        else:
            verifications.append(str(item))
    invalidators = [str(item) for item in report.get("invalidators") or []]
    return "\n".join([
        f"行业机会 | {report.get('industry_id', '-')}",
        f"stage: {report.get('opportunity_stage', '-')}",
        f"why_now: {report.get('why_now', '-')}",
        f"delta: {'; '.join(str(item) for item in delta) or '-'}",
        f"evidence_sources: {', '.join(sources) or '-'}",
        f"next_verification: {'; '.join(verifications) or '-'}",
        f"invalidators: {'; '.join(invalidators) or '-'}",
    ])
