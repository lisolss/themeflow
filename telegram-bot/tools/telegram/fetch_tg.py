from __future__ import annotations

import argparse
import asyncio
import configparser
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    TZ = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:  # minimal isolated venv may not include tzdata
    TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")

try:
    from telethon import TelegramClient
except ImportError:  # pragma: no cover - optional runtime dependency
    TelegramClient = None

try:
    import python_socks
except ImportError:  # pragma: no cover - optional runtime dependency
    python_socks = None



def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ThemeFlow isolated Telegram incremental fetcher")
    parser.add_argument("--config", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--state-file", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--start", default=None)
    parser.add_argument("--end", default=None)
    return parser.parse_args()


def load_state(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def save_state(path: Path, end_time: datetime, status: str, error: str = "", *, channel: str | None = None, channel_result: dict | None = None) -> None:
    state = load_state(path)
    channels = state.get("channels") if isinstance(state.get("channels"), dict) else {}
    if channel:
        previous = channels.get(channel) if isinstance(channels.get(channel), dict) else {}
        current = dict(previous)
        current.update({
            "channel": channel,
            "status": status,
            "last_run_at": datetime.now(timezone.utc).astimezone(TZ).isoformat(),
            "error": error,
        })
        if status == "success":
            current["last_run_end_time"] = end_time.strftime("%Y-%m-%d %H:%M:%S")
            if channel_result and channel_result.get("last_item_id") is not None:
                current["last_item_id"] = str(channel_result["last_item_id"])
        channels[channel] = current
        state["channels"] = channels
        state["schema_version"] = "telegram_fetch_v2"
        state["last_run_at"] = current["last_run_at"]
        if status == "success":
            successful_ends = [
                str(item.get("last_run_end_time") or "")
                for item in channels.values()
                if isinstance(item, dict) and item.get("status") == "success" and item.get("last_run_end_time")
            ]
            if successful_ends:
                state["last_run_end_time"] = max(successful_ends)
        state["status"] = "partial" if status == "error" else status
        state["error"] = error
    else:
        # Keep compatibility with the old single-cursor state format.
        state.update({
            "last_run_end_time": end_time.strftime("%Y-%m-%d %H:%M:%S"),
            "last_run_at": datetime.now(timezone.utc).astimezone(TZ).isoformat(),
            "status": status,
            "error": error,
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def finalize_run_state(path: Path, results: list[dict]) -> str:
    failed = [item for item in results if item.get("status") == "error"]
    successful = [item for item in results if item.get("status") != "error"]
    status = "partial" if failed and successful else ("error" if failed else "success")
    errors = "; ".join(
        str(item.get("error") or "")
        for item in failed
        if str(item.get("error") or "").strip()
    )
    state = load_state(path)
    state["status"] = status
    state["error"] = errors
    state["last_run_at"] = datetime.now(timezone.utc).astimezone(TZ).isoformat()
    channels = state.get("channels") if isinstance(state.get("channels"), dict) else {}
    successful_ends = [
        str(item.get("last_run_end_time") or "")
        for item in channels.values()
        if isinstance(item, dict) and item.get("status") == "success" and item.get("last_run_end_time")
    ]
    if successful_ends:
        state["last_run_end_time"] = max(successful_ends)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return status


def parse_time(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)


def resolve_window(args: argparse.Namespace, state: dict, channel: str | None = None) -> tuple[datetime, datetime]:
    end_time = parse_time(args.end) if args.end else datetime.now(TZ)
    if args.start:
        start_time = parse_time(args.start)
    else:
        channels = state.get("channels") if isinstance(state.get("channels"), dict) else {}
        channel_state = channels.get(channel) if channel else None
        previous = ""
        if isinstance(channel_state, dict):
            previous = str(channel_state.get("last_run_end_time") or "").strip()
        if not previous:
            # One-time compatibility with v1 global state.
            previous = str(state.get("last_run_end_time") or "").strip()
        start_time = parse_time(previous) if previous else end_time - timedelta(hours=24)
    if end_time - start_time > timedelta(hours=24):
        start_time = end_time - timedelta(hours=24)
    return start_time, end_time


def load_settings(path: Path) -> tuple[int, str, str, list[str], str | None, int | None]:
    config = configparser.ConfigParser()
    config.read(path, encoding="utf-8")
    credentials = config["Credentials"]
    settings = config["Settings"]
    channels = [item.strip() for item in settings.get("channels", "").split(",") if item.strip()]
    proxy_host = settings.get("proxy_host", "").strip() or None
    proxy_port = settings.getint("proxy_port", fallback=0) or None
    return (
        credentials.getint("api_id"),
        credentials.get("api_hash"),
        credentials.get("phone"),
        channels,
        proxy_host,
        proxy_port,
    )


def merge_messages(existing: list[dict], incoming: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for row in [*existing, *incoming]:
        if not isinstance(row, dict):
            continue
        message_id = str(row.get("id") or "").strip()
        if not message_id:
            continue
        merged[message_id] = dict(row)

    def sort_key(row: dict) -> tuple[str, int, str]:
        message_id = str(row.get("id") or "")
        try:
            numeric_id = int(message_id)
        except ValueError:
            numeric_id = -1
        return (str(row.get("date") or ""), numeric_id, message_id)

    return sorted(merged.values(), key=sort_key)


def load_message_spool(path: Path) -> list[dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return []
    return payload if isinstance(payload, list) else []


async def fetch_channel(client, channel: str, start_time: datetime, end_time: datetime, output_dir: Path) -> dict:
    entity = int(channel) if channel.lstrip("-").isdigit() else channel
    rows: list[dict] = []
    async for message in client.iter_messages(entity, offset_date=end_time):
        message_time = message.date.astimezone(TZ) if message.date.tzinfo else message.date.replace(tzinfo=TZ)
        if message_time < start_time:
            break
        if message.text and start_time <= message_time <= end_time:
            rows.append({"id": message.id, "date": message_time.strftime("%Y-%m-%d %H:%M:%S"), "text": message.text})
    rows.sort(key=lambda row: (row["date"], int(row["id"])))
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{channel.lstrip('@')}.json"
    merged_rows = merge_messages(load_message_spool(path), rows)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(merged_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)
    return {
        "channel": channel,
        "count": len(rows),
        "spool_count": len(merged_rows),
        "last_item_id": str(rows[-1]["id"]) if rows else None,
        "path": str(path),
    }


async def run(args: argparse.Namespace) -> int:
    config_path = Path(args.config).resolve()
    output_dir = Path(args.output_dir).resolve()
    state_path = Path(args.state_file).resolve()
    session = Path(args.session).resolve()
    state = load_state(state_path)
    if TelegramClient is None:
        fallback_end = parse_time(args.end) if args.end else datetime.now(TZ)
        save_state(state_path, fallback_end, "unavailable", "telethon_not_installed")
        print(json.dumps({"status": "unavailable", "reason": "telethon_not_installed"}, ensure_ascii=False))
        return 2
    api_id, api_hash, phone, channels, proxy_host, proxy_port = load_settings(config_path)
    proxy = None
    if proxy_host and proxy_port and python_socks is not None:
        proxy = (python_socks.ProxyType.SOCKS5, proxy_host, proxy_port)
    session.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(session), api_id, api_hash, proxy=proxy)
    results = []
    try:
        await client.start(phone=phone)
        for channel in channels:
            start_time, end_time = resolve_window(args, state, channel)
            try:
                result = await fetch_channel(client, channel, start_time, end_time, output_dir)
                result["start"] = start_time.isoformat()
                result["end"] = end_time.isoformat()
                results.append(result)
                save_state(state_path, end_time, "success", "", channel=channel, channel_result=result)
                state = load_state(state_path)
            except Exception as exc:  # isolate channels and preserve that channel's cursor
                error = str(exc)
                result = {"channel": channel, "status": "error", "error": error, "start": start_time.isoformat(), "end": end_time.isoformat()}
                results.append(result)
                save_state(state_path, end_time, "error", error, channel=channel)
                state = load_state(state_path)
        status = finalize_run_state(state_path, results)
        print(json.dumps({"status": status, "results": results}, ensure_ascii=False))
        return 0 if status != "error" else 1
    except Exception as exc:
        end_time = parse_time(args.end) if args.end else datetime.now(TZ)
        save_state(state_path, end_time, "error", str(exc))
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return 1
    finally:
        await client.disconnect()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
