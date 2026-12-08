"""Разведка YouDo, шаг 2: запрос второй страницы ленты через fetch внутри браузера
и разбор страницы одного задания (какие данные там есть).

Запуск: .venv/bin/python tools/recon_youdo_task.py <task_id>
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "recon" / "youdo_task"
PROFILE = ROOT / ".chrome-profile"
TASK_ID = sys.argv[1]

FEED_BODY = {"q": "", "list": "all", "status": "opened", "radius": 50, "lat": 55.755864,
             "lng": 37.617698, "page": 2, "noOffers": False, "onlySbr": False, "onlyB2B": False,
             "onlyVacancies": False, "priceMin": "", "sortType": 1, "onlyVirtual": False,
             "categories": ["all"]}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    captured = []

    def on_response(resp):
        if "youdo.com" not in resp.url or "json" not in resp.headers.get("content-type", ""):
            return
        if any(s in resp.url for s in ("sentry", "traces", "adfox", "webmanifest")):
            return
        try:
            captured.append({"url": resp.url, "method": resp.request.method,
                             "post_data": resp.request.post_data, "body": resp.json()})
            print("captured", resp.request.method, resp.url, flush=True)
        except Exception:
            pass

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("response", on_response)

        page.goto("https://youdo.com/tasks-all-opened-all", wait_until="domcontentloaded")
        page.wait_for_timeout(3000)
        feed2 = page.evaluate(
            """async (body) => {
                const r = await fetch('/api/tasks/tasks/', {method: 'POST',
                    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
                return {status: r.status, json: await r.json().catch(() => null)};
            }""", FEED_BODY)
        (OUT / "feed_page2.json").write_text(json.dumps(feed2, ensure_ascii=False, indent=1))
        print("feed page2 status", feed2["status"],
              "items", len(((feed2.get("json") or {}).get("ResultObject") or {}).get("Items") or []))

        page.wait_for_timeout(4000)
        page.goto(f"https://youdo.com/t{TASK_ID}", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        (OUT / "task.html").write_text(page.content())
        (OUT / "task.txt").write_text(page.inner_text("body"))
        ctx.close()

    (OUT / "captured.json").write_text(json.dumps(captured, ensure_ascii=False, indent=1))
    print("done")


if __name__ == "__main__":
    main()
