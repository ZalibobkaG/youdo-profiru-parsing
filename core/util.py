import json
import random
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text())


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def pause(rng) -> None:
    time.sleep(random.uniform(*rng))


def next_data(html: str) -> dict | None:
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def to_int(value) -> int | None:
    if value is None:
        return None
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else None


def blacklist_word(words: list[str], *texts: str | None) -> str | None:
    """Первое слово из чёрного списка, найденное в текстах (без учёта регистра)."""
    joined = " ".join(t for t in texts if t).lower()
    return next((w for w in words if w.lower() in joined), None)


def notify(title: str, text: str) -> None:
    """Уведомление macOS (например, «пройди капчу»). В контейнере osascript нет: только вывод в лог."""
    if shutil.which("osascript"):
        script = f'display notification {json.dumps(text)} with title {json.dumps(title)} sound name "Glass"'
        subprocess.run(["osascript", "-e", script], check=False)
    print(f"[!] {title}: {text}", flush=True)


def log(msg: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {msg}", flush=True)
