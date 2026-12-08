"""Профи.ру: публичные страницы услуг (Москва).

С каждой страницы берём из JSON __NEXT_DATA__:
- число мастеров, отзывов, средний рейтинг, мин./макс. цену;
- «Решили N задач по этой услуге за 12 месяцев» (показатель спроса);
- прайс подуслуг («от X ₽ за ед.»).
Ссылки на другие услуги с открытой страницы добавляются в очередь (discover).
"""
import json
import re
import time
from pathlib import Path

import httpx

from core.db import connect
from core.util import ROOT, load_config, log, next_data, now_iso, pause, to_int, today

BASE = "https://profi.ru"
GROUPS = ["artist", "autoinstructor", "buhgaltery_i_yuristy", "domashnii_personal", "it_freelance",
          "krasota", "raznoe", "remont", "repetitor", "sport", "veterinar"]
LINK_RE = re.compile(r'href="(/(?:%s)/[a-z0-9_\-]+/(?:[a-z0-9_\-]+/)?)"' % "|".join(GROUPS))
SEED_FILE = ROOT / "data" / "recon" / "profi" / "service_urls.txt"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "ru-RU,ru;q=0.9",
}


class Blocked(Exception):
    pass


# При сетевой ошибке, 403/429 или 5xx: подождать столько секунд и запросить ту же страницу снова.
RETRY_WAITS = [2, 30, 120]


def get_with_retries(client: httpx.Client, url: str) -> httpx.Response:
    for wait in [0] + RETRY_WAITS:
        if wait:
            log(f"Профи: {url}: {problem}, жду {wait} с и пробую снова")
            time.sleep(wait)
        try:
            response = client.get(BASE + url)
        except httpx.HTTPError as e:
            problem = f"ошибка сети ({e.__class__.__name__})"
            continue
        if response.status_code in (403, 429) or response.status_code >= 500:
            problem = f"HTTP {response.status_code}"
            continue
        return response
    raise Blocked(f"{url}: {problem}, повторы не помогли")


def seed(conn, client: httpx.Client, delay) -> None:
    """Заполнить очередь: файл из разведки + страницы каталога групп."""
    urls = set()
    if SEED_FILE.exists():
        urls |= set(SEED_FILE.read_text().split())
    if conn.execute("SELECT COUNT(*) FROM profi_pages").fetchone()[0] == 0:
        for g in GROUPS:
            r = client.get(f"{BASE}/catalog/{g}/")
            if r.status_code == 200:
                urls |= set(LINK_RE.findall(r.text))
            pause(delay)
    add_pages(conn, urls)


def add_pages(conn, urls) -> int:
    ts = now_iso()
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO profi_pages(url, grp, discovered_at) VALUES (?, ?, ?)",
        [(u, u.split("/")[1], ts) for u in urls])
    conn.commit()
    return conn.total_changes - before


def parse_page(url: str, html: str) -> dict | None:
    data = next_data(html)
    try:
        lego = data["props"]["pageProps"]["legoData"]["legoLandingData"]
    except (TypeError, KeyError):
        return None
    stats = (lego.get("microdata") or {}).get("statistics") or {}
    page_stats = (lego.get("pageData") or {}).get("statistics") or {}
    micro = lego.get("microdata") or {}
    header = next((b for b in lego.get("blocks") or [] if b.get("__typename") == "LegoLandingHeaderBlock"), {})
    title = (micro.get("serviceName") or ((header.get("titles") or {}).get("title")) or "")
    canonical = (lego.get("pageData") or {}).get("pathname") or url
    solved = None
    prices = []
    for block in lego.get("blocks") or []:
        kind = block.get("__typename", "")
        if kind == "LegoLandingReviewsWithOrderBlock":
            sub = ((block.get("titles") or {}).get("subtitle")) or ""
            m = re.search(r"Решили\s+([\d\s]+)\s+задач", sub)
            if m:
                solved = to_int(m.group(1))
        if kind == "LegoLandingPriceTableBlock":
            for p in block.get("prices") or []:
                price = p.get("price") or {}
                prices.append({
                    "name": p.get("name"), "link": p.get("link"),
                    "price_from": to_int(price.get("from")), "price_to": to_int(price.get("to")),
                    "unit": ((p.get("edizm") or {}).get("nominativeCase")),
                })
    return {
        "url": canonical, "grp": canonical.split("/")[1], "title": title.strip(),
        "profiles_count": stats.get("profilesCount") or page_stats.get("profilesCount"),
        "reviews_count": stats.get("reviewsCount") or page_stats.get("reviewsCount"),
        "avg_rating": stats.get("averageRating") or page_stats.get("averageRating"),
        "price_min": stats.get("priceMin") or page_stats.get("priceMin") or None,
        "price_max": stats.get("priceMax") or None,
        "solved_12m": solved, "prices": prices,
    }


def run(limit: int | None = None) -> dict:
    cfg = load_config()["profi"]
    delay = cfg["delay"]
    max_pages = limit if limit is not None else (cfg.get("max_pages") or 0)
    conn = connect()
    run_id = conn.execute("INSERT INTO runs(source, started_at) VALUES ('profi', ?)",
                          (now_iso(),)).lastrowid
    conn.commit()
    date = today()
    stats = {"fetched": 0, "parsed": 0, "discovered": 0}
    status = "ok"
    with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as client:
        seed(conn, client, delay)
        # Сначала страницы, которые сегодня ещё не обновлялись, начиная с самых старых.
        rows = conn.execute(
            "SELECT url FROM profi_pages WHERE last_fetched IS NULL OR substr(last_fetched,1,10) < ? "
            "ORDER BY last_fetched IS NOT NULL, last_fetched", (date,)).fetchall()
        queue = [r["url"] for r in rows]
        log(f"Профи: в очереди {len(queue)} страниц")
        consecutive_bad = 0
        try:
            i = 0
            while i < len(queue):
                if max_pages and stats["fetched"] >= max_pages:
                    break
                url = queue[i]
                i += 1
                r = get_with_retries(client, url)
                stats["fetched"] += 1
                conn.execute("UPDATE profi_pages SET last_fetched=?, last_status=? WHERE url=?",
                             (now_iso(), r.status_code, url))
                page = parse_page(url, r.text) if r.status_code == 200 else None
                if page is None:
                    consecutive_bad += 1
                    if consecutive_bad >= 5:
                        raise Blocked("5 страниц подряд без данных: похоже на блокировку")
                    pause(delay)
                    continue
                consecutive_bad = 0
                stats["parsed"] += 1
                conn.execute(
                    "INSERT OR REPLACE INTO profi_service_stats VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (date, page["url"], page["grp"], page["title"], page["profiles_count"],
                     page["reviews_count"], page["avg_rating"], page["solved_12m"],
                     page["price_min"], page["price_max"]))
                conn.executemany(
                    "INSERT OR REPLACE INTO profi_prices VALUES (?,?,?,?,?,?,?)",
                    [(date, page["url"], p["name"], p["link"], p["price_from"], p["price_to"], p["unit"])
                     for p in page["prices"] if p["name"]])
                if cfg.get("discover", True):
                    found = set(LINK_RE.findall(r.text)) | {
                        p["link"] for p in page["prices"] if p["link"] and LINK_RE.match(f'href="{p["link"]}"')}
                    new = add_pages(conn, found)
                    if new:
                        stats["discovered"] += new
                        queue.extend(sorted(found - set(queue)))
                conn.commit()
                if stats["fetched"] % 25 == 0:
                    log(f"Профи: {stats['fetched']} страниц, новых ссылок {stats['discovered']}")
                pause(delay)
        except Blocked as e:
            status = f"blocked: {e}"
            log(f"Профи: остановка, {e}")
        except KeyboardInterrupt:
            status = "interrupted"
    conn.execute("UPDATE runs SET finished_at=?, status=?, stats=? WHERE id=?",
                 (now_iso(), status, json.dumps(stats), run_id))
    conn.commit()
    log(f"Профи: готово, {stats}, статус {status}")
    return stats
