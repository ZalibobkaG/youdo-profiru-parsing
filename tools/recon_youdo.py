"""Разведка YouDo: открывает ленту заданий в настоящем Chrome и сохраняет JSON-ответы,
которые страница получает от сервера. Нужна, чтобы понять внутренние запросы ленты.

Запуск: .venv/bin/python tools/recon_youdo.py [секунд_ожидания]
Результат: data/recon/youdo/*.json и index.txt
"""
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "recon" / "youdo"
PROFILE = ROOT / ".chrome-profile"
URL = "https://youdo.com/tasks-all-opened-all"
WAIT = int(sys.argv[1]) if len(sys.argv) > 1 else 60


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    index = []

    def on_response(resp):
        ctype = resp.headers.get("content-type", "")
        if "json" not in ctype or "youdo" not in resp.url:
            return
        try:
            body = resp.json()
        except Exception:
            return
        name = f"{len(index):03d}.json"
        (OUT / name).write_text(json.dumps(
            {"url": resp.url, "method": resp.request.method,
             "post_data": resp.request.post_data, "status": resp.status, "body": body},
            ensure_ascii=False, indent=1))
        index.append(f"{name}\t{resp.status}\t{resp.request.method}\t{resp.url}")
        print(index[-1], flush=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("response", on_response)
        page.goto(URL, wait_until="domcontentloaded")
        deadline = time.time() + WAIT
        while time.time() < deadline:
            page.wait_for_timeout(2000)
        (OUT / "page.html").write_text(page.content())
        (OUT / "page.txt").write_text(page.inner_text("body"))
        ctx.close()

    (OUT / "index.txt").write_text("\n".join(index))
    print(f"saved {len(index)} json responses to {OUT}")


if __name__ == "__main__":
    main()
