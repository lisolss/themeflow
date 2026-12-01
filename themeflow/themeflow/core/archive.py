from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4


def atomic_write_json(path: Path | str, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        tmp.write_text(encoded, encoding="utf-8")
        for attempt in range(8):
            try:
                os.replace(tmp, target)
                return target
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        tmp.unlink(missing_ok=True)
    return target


def atomic_write_jsonl(path: Path | str, rows: Iterable[Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target


def append_jsonl(path: Path | str, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    return target


def append_jsonl_many(path: Path | str, payloads: Iterable[Any]) -> Path:
    """一次打开文件追加多行，写入内容/顺序与逐条调用 :func:`append_jsonl` 完全一致。

    逐条 ``append_jsonl`` 每次都要 ``mkdir`` + ``open`` + ``close``；批量归档
    8,800 条时实测这三类系统调用各发生 8,807 次，是归档耗时的主要来源。
    """
    target = Path(path)
    materialized = list(payloads)
    if not materialized:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        for payload in materialized:
            fh.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    return target


def read_jsonl(path: Path | str) -> list[Any]:
    target = Path(path)
    if not target.exists():
        return []
    rows = []
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows
