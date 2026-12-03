"""Oddiy .env o'quvchi. Docker o'zi bergan qiymatni bosmaydi."""
import os
from pathlib import Path


def load_env(path: Path | None = None) -> None:
    env_path = path or Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        if key == "SQLITE_PATH" and not Path(value).parent.exists():
            continue
        os.environ.setdefault(key, value)
