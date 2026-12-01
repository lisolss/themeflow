from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class TelegramFetchPaths:
    project_root: Path
    config_path: Path
    output_dir: Path
    session_dir: Path
    state_path: Path
    lock_path: Path

    def as_dict(self) -> dict[str, str]:
        return {key: str(value) for key, value in asdict(self).items()}


def default_telegram_paths(project_root: Path | str) -> TelegramFetchPaths:
    root = Path(project_root).resolve()
    data = root / "data" / "telegram"
    return TelegramFetchPaths(
        project_root=root,
        config_path=root / "configs" / "telegram_fetch.local.ini",
        output_dir=data / "messages",
        session_dir=data / "session",
        state_path=data / "last_run_info.json",
        lock_path=data / "telegram_fetch.lock",
    )


def should_advance_watermark(success: bool, previous_item_id: str | None, new_item_id: str | None) -> bool:
    return bool(success and new_item_id and new_item_id != previous_item_id)


class TelegramRunLock:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._fd: int | None = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(self._fd, str(os.getpid()).encode("ascii"))
            return True
        except FileExistsError:
            return False

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        self.path.unlink(missing_ok=True)
