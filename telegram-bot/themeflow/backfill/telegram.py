from __future__ import annotations

import argparse
import configparser
import json
import shutil
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any


def probe_from_existing_json(input_path: Path | str, output_path: Path | str, start: str, end: str) -> dict[str, Any]:
    rows = json.loads(Path(input_path).read_text(encoding="utf-8-sig"))
    filtered = [
        _normalize_row(row)
        for row in rows
        if _in_range(str(row.get("date") or ""), start, end)
    ]
    return write_probe_result(filtered, output_path)


async def fetch_telegram_history(args: argparse.Namespace) -> dict[str, Any]:
    from telethon import TelegramClient
    import python_socks

    config = _load_config(args.config)
    api_id = int(args.api_id or config.get("Credentials", "api_id"))
    api_hash = str(args.api_hash or config.get("Credentials", "api_hash"))
    phone = str(args.phone or config.get("Credentials", "phone"))
    channel = str(args.channel or config.get("Settings", "channels").split(",")[0].strip())
    proxy_spec = str(args.proxy or config.get("Settings", "proxy", fallback=""))
    session_base = _prepare_session_base(args.session_base, args.copy_session_from)
    tz = _china_tz()
    start_dt = datetime.strptime(args.start, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
    end_dt = datetime.strptime(args.end, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
    proxy = _proxy_tuple(proxy_spec, python_socks)
    client = TelegramClient(session_base, api_id, api_hash, proxy=proxy)
    await client.start(phone=phone)
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    chunk_days = int(getattr(args, "chunk_days", 0) or 0)
    max_messages = int(getattr(args, "max_messages", 0) or 0)
    try:
        entity = int(channel)
    except ValueError:
        entity = channel
    try:
        for window_start, window_end in _date_windows(start_dt, end_dt, chunk_days):
            remaining = max_messages - len(rows) if max_messages else 0
            if max_messages and remaining <= 0:
                break
            chunk_rows, error = await _collect_message_rows(
                client.iter_messages(entity, offset_date=window_end),
                start_dt=window_start,
                end_dt=window_end,
                tz=tz,
                channel=channel,
                max_messages=remaining,
            )
            rows.extend(chunk_rows)
            if error:
                error["window_start"] = window_start.strftime("%Y-%m-%d %H:%M:%S")
                error["window_end"] = window_end.strftime("%Y-%m-%d %H:%M:%S")
                errors.append(error)
            write_probe_result(rows, args.output, status=_fetch_status(rows, errors), errors=errors)
    finally:
        await client.disconnect()
    rows.sort(key=lambda item: (str(item.get("date") or ""), int(item.get("id") or 0)))
    return write_probe_result(rows, args.output, status=_fetch_status(rows, errors), errors=errors)


async def _collect_message_rows(
    iterator,
    start_dt: datetime,
    end_dt: datetime,
    tz,
    channel: str,
    max_messages: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    rows: list[dict[str, Any]] = []
    try:
        async for message in iterator:
            message_dt = _message_datetime(message.date, tz)
            if message_dt < start_dt:
                break
            if message.text and start_dt <= message_dt <= end_dt:
                rows.append({
                    "id": message.id,
                    "date": message_dt.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S"),
                    "text": message.text,
                    "source": f"tg:{str(channel).replace('@', '')}",
                    "title": "",
                    "link": "",
                })
                if max_messages and len(rows) >= max_messages:
                    break
    except Exception as exc:
        return rows, {
            "error_type": type(exc).__name__,
            "error_message": str(exc),
        }
    return rows, None


def _date_windows(start_dt: datetime, end_dt: datetime, chunk_days: int = 0) -> list[tuple[datetime, datetime]]:
    if chunk_days <= 0:
        return [(start_dt, end_dt)]
    windows: list[tuple[datetime, datetime]] = []
    current = start_dt
    step = timedelta(days=chunk_days)
    while current <= end_dt:
        window_end = min(end_dt, current + step - timedelta(seconds=1))
        windows.append((current, window_end))
        current = window_end + timedelta(seconds=1)
    return windows


def write_probe_result(
    rows: list[dict[str, Any]],
    output_path: Path | str,
    status: str = "ok",
    errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    normalized = [_normalize_row(row) for row in rows]
    normalized.sort(key=lambda item: (str(item.get("date") or ""), int(item.get("id") or 0)))
    output.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = summarize_rows(normalized)
    summary["status"] = status
    summary["errors"] = list(errors or [])
    summary["error_count"] = len(errors or [])
    summary["output"] = str(output)
    return summary


def summarize_telegram_file(path: Path | str) -> dict[str, Any]:
    rows = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return summarize_rows([_normalize_row(row) for row in rows])


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    dates = [str(row.get("date") or "")[:10] for row in rows if str(row.get("date") or "")]
    return {
        "messages_count": len(rows),
        "date_min": min(dates) if dates else "",
        "date_max": max(dates) if dates else "",
        "keyword_hits": _keyword_hits(rows),
    }


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "date": str(row.get("date") or ""),
        "text": str(row.get("text") or row.get("message") or ""),
        "source": str(row.get("source") or "tg"),
        "title": str(row.get("title") or ""),
        "link": str(row.get("link") or ""),
    }


def _in_range(date_text: str, start: str, end: str) -> bool:
    text = str(date_text or "")[:19]
    return start <= text <= end


def _keyword_hits(rows: list[dict[str, Any]]) -> dict[str, int]:
    keywords = ["MLCC", "被动元件", "人形机器人", "物理AI", "具身智能", "光模块", "CPO", "CPU", "算力"]
    hits = {keyword: 0 for keyword in keywords}
    for row in rows:
        text = str(row.get("text") or "")
        for keyword in keywords:
            if keyword.lower() in text.lower():
                hits[keyword] += 1
    return {key: value for key, value in hits.items() if value}


def _message_datetime(value: datetime, tz) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).astimezone(tz)
    return value.astimezone(tz)


def _fetch_status(rows: list[dict[str, Any]], errors: list[dict[str, Any]]) -> str:
    if not errors:
        return "ok"
    if rows:
        return "partial"
    return "error"


def _load_config(path: str | None) -> configparser.ConfigParser:
    config = configparser.ConfigParser()
    if path:
        config.read(path, encoding="utf-8")
    return config


def _prepare_session_base(session_base: str, copy_session_from: str | None) -> str:
    target = Path(session_base)
    target.parent.mkdir(parents=True, exist_ok=True)
    target_session = target.with_suffix(".session")
    if copy_session_from and not target_session.exists():
        source = Path(copy_session_from)
        if source.exists():
            shutil.copy2(source, target_session)
    return str(target)


def _proxy_tuple(proxy_spec: str, python_socks_module):
    if not proxy_spec:
        return None
    if proxy_spec.startswith("socks5://"):
        host_port = proxy_spec.removeprefix("socks5://")
        host, port = host_port.split(":", 1)
        return (python_socks_module.ProxyType.SOCKS5, host, int(port))
    return None


def _china_tz():
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo("Asia/Shanghai")
    except Exception:
        return timezone(timedelta(hours=8))
