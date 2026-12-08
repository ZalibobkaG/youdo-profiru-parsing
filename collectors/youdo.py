"""YouDo: лента открытых заданий в Москве + судьба каждого задания.

Работает через настоящий Chrome (видимое окно, отдельный профиль .chrome-profile):
сайт защищён JS-проверкой, обычный HTTP-клиент её не проходит. Запросы делаются
изнутри открытой страницы тем же способом, что и сам сайт, в спокойном темпе.
Если появится капча, скрипт ставит работу на паузу и присылает уведомление:
её нужно пройти руками в открытом окне.

Прогон:
1. Лента: все страницы /api/tasks/tasks/ → список открытых задач.
   Число откликов лента не отдаёт (OffersCount всегда 0), оно есть только на странице задания.
2. Новые задачи: открываем страницу задания → категория, дата создания, бюджет, просмотры, отклики.
3. Задачи старше суток, у которых отклики смотрели только в первые сутки: открываем страницу ещё раз.
4. Исчезнувшие из ленты: открываем страницу ещё раз → чем кончилось (исполнитель, закрыта, не выполнена).
Каждое открытие страницы пишет снимок числа откликов в youdo_snapshots.
"""
import json
import os

from playwright.sync_api import Error as PlaywrightError, Page, sync_playwright

from core.db import connect
from core.util import ROOT, blacklist_word, load_config, log, next_data, notify, now_iso, pause, to_int

PROFILE = ROOT / ".chrome-profile"
FEED_URL = "https://youdo.com/tasks-all-opened-all"

FETCH_FEED_JS = """async (body) => {
    try {
        const r = await fetch('/api/tasks/tasks/', {method: 'POST', credentials: 'include',
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
        const text = await r.text();
        return {status: r.status, text};
    } catch (e) { return {status: 0, text: String(e)}; }
}"""

FETCH_HTML_JS = """async (url) => {
    try {
        const r = await fetch(url, {credentials: 'include'});
        return {status: r.status, text: await r.text()};
    } catch (e) { return {status: 0, text: String(e)}; }
}"""


class Blocked(Exception):
    pass


def feed_body(cfg: dict, page_no: int) -> dict:
    return {"q": "", "list": "all", "status": "opened", "radius": cfg["radius_km"],
            "lat": cfg["lat"], "lng": cfg["lng"], "page": page_no, "noOffers": False,
            "onlySbr": False, "onlyB2B": False, "onlyVacancies": False, "priceMin": "",
            "sortType": 1, "onlyVirtual": False, "categories": ["all"]}


# Если сайт не отвечает или показывает проверку/капчу: подождать столько секунд,
# заново открыть ленту и повторить запрос. После последней паузы прогон останавливается.
RETRY_WAITS = [2, 30, 120]


def open_feed(page: Page) -> bool:
    """Открыть ленту и подождать до 60 с, пока сайт пустит (JS-проверка проходит сама)."""
    try:
        page.goto(FEED_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_function("document.body && document.body.innerText.includes('Найдено')",
                               timeout=60000)
        return True
    except PlaywrightError:
        return False


def fetch_with_reentry(page: Page, js: str, arg, is_ok, what: str) -> dict:
    for wait in [0] + RETRY_WAITS:
        if wait:
            log(f"YouDo: {what}: сайт не ответил как обычно, жду {wait} с и захожу заново")
            page.wait_for_timeout(wait * 1000)
            if not open_feed(page):
                continue
        try:
            res = page.evaluate(js, arg)
        except PlaywrightError as e:
            res = {"status": 0, "text": str(e)}
        if is_ok(res):
            return res
    raise Blocked(f"{what}: не помогли повторы")


def call_feed(page: Page, cfg: dict, page_no: int) -> dict:
    res = fetch_with_reentry(
        page, FETCH_FEED_JS, feed_body(cfg, page_no),
        lambda r: r["status"] == 200 and '"IsSuccess":true' in r["text"], f"лента, страница {page_no}")
    return json.loads(res["text"])["ResultObject"]


def locality_from_address(address: str | None) -> str | None:
    if not address:
        return None
    if "удален" in address.lower():
        return "удалённо"
    return address.rsplit(",", 1)[-1].strip()


def upsert_from_feed(conn, item: dict, ts: str) -> bool:
    """Записать задачу из ленты. Возвращает True, если задача новая."""
    exists = conn.execute("SELECT 1 FROM youdo_tasks WHERE id=?", (item["Id"],)).fetchone()
    address = item.get("Address")
    values = dict(
        id=item["Id"], title=item.get("Name"), category_flag=item.get("CategoryFlag"),
        price_amount=item.get("PriceAmount") or None, budget_text=item.get("BudgetDescription"),
        budget_max=to_int(item.get("BudgetDescription")),
        is_sbr=int(bool(item.get("IsSbr"))), is_b2b=int(bool(item.get("IsB2B"))),
        is_regular=int(bool(item.get("IsRegular"))), locality=locality_from_address(address), ts=ts)
    if exists:
        conn.execute(
            "UPDATE youdo_tasks SET title=:title, price_amount=:price_amount, budget_text=:budget_text, "
            "budget_max=COALESCE(:budget_max, budget_max), "
            "last_seen_open=:ts, gone_from_feed_at=NULL, "
            "final_checked_at=NULL WHERE id=:id", values)
    else:
        conn.execute(
            "INSERT INTO youdo_tasks(id, title, category_flag, price_amount, budget_text, budget_max, is_sbr, "
            "is_b2b, is_regular, locality, first_seen, last_seen_open) VALUES (:id, :title, "
            ":category_flag, :price_amount, :budget_text, :budget_max, :is_sbr, :is_b2b, :is_regular, :locality, "
            ":ts, :ts)", values)
    return not exists


def fetch_task(page: Page, task_id: int) -> dict | None:
    """Данные страницы задания. None, если задание удалено или скрыто."""
    res = fetch_with_reentry(
        page, FETCH_HTML_JS, f"/t{task_id}",
        lambda r: r["status"] == 404 or (r["status"] == 200 and "__NEXT_DATA__" in r["text"]),
        f"задание {task_id}")
    if res["status"] != 200:
        return None
    data = next_data(res["text"]) or {}
    state = (((data.get("props") or {}).get("initialState") or {}).get("taskState") or {})
    info = state.get("taskInfo")
    if not info:
        return None
    statuses = state.get("taskStatuses") or {}
    dates = info.get("dates") or {}
    price = info.get("price") or {}
    prange = info.get("priceRange") or {}
    sub = info.get("subCategoryInfo") or {}
    addr = (info.get("addresses") or [{}])[0] or {}
    lat, lng = addr.get("lat"), addr.get("lng")
    return dict(
        id=task_id, title=info.get("title"), description=info.get("description"),
        category_name=info.get("categoryName"), subcategory_code=sub.get("code"),
        subcategory_name=sub.get("name"),
        budget_max=price.get("ownBudget") or prange.get("max"),
        price_range=prange.get("description"),
        is_virtual=int(bool(info.get("isVirtual"))), is_vacancy=int(bool(info.get("isVacancy"))),
        locality="удалённо" if info.get("isVirtual") else addr.get("locality"),
        lat=round(lat, 2) if lat else None, lng=round(lng, 2) if lng else None,
        created_at=dates.get("creationDateTime"), need_begin_at=dates.get("needBeginDateTime"),
        status_code=statuses.get("code"),
        is_open=int(bool(statuses.get("isOpen"))), is_in_process=int(bool(statuses.get("isInProcess"))),
        is_finished=int(bool(statuses.get("isFinished"))), is_closed=int(bool(statuses.get("isClosed"))),
        is_undone=int(bool(statuses.get("isUndone"))),
        has_executor=int(bool(info.get("isHaveExecutor"))),
        offers_count=info.get("offersCount"), view_count=info.get("viewCount"),
        insufficient_executors=int(bool(state.get("insufficientExecutorsWarning"))),
    )


def save_detail(conn, run_id: int, d: dict, ts: str, stamp_column: str) -> None:
    conn.execute("INSERT OR REPLACE INTO youdo_snapshots VALUES (?,?,?,?)",
                 (run_id, d["id"], ts, d["offers_count"]))
    d = dict(d, ts=ts)
    sets = ", ".join(f"{k}=COALESCE(:{k}, {k})" for k in d if k not in ("id", "ts"))
    conn.execute(f"UPDATE youdo_tasks SET {sets}, {stamp_column}=:ts WHERE id=:id", d)


def mark_skipped(conn, task_id: int, word: str, ts: str) -> None:
    """Задача из чёрного списка: больше не учитывается и не попадает в выгрузку."""
    conn.execute("INSERT OR IGNORE INTO youdo_skipped VALUES (?, ?, ?)", (task_id, word, ts))


def run(limit: int | None = None) -> dict:
    cfg = load_config()["youdo"]
    max_pages = limit if limit is not None else (cfg.get("max_pages") or 0)
    conn = connect()
    started = now_iso()
    run_id = conn.execute("INSERT INTO runs(source, started_at) VALUES ('youdo', ?)", (started,)).lastrowid
    conn.commit()
    stats = {"total_reported": None, "pages": 0, "seen": 0, "new": 0, "details": 0,
             "gone": 0, "rechecked": 0, "final_checked": 0, "feed_complete": False, "skipped": 0}
    status = "ok"
    blacklist = cfg["blacklist"]
    # Уже собранные задачи сверяем со списком заново: его могли дополнить.
    for row in conn.execute("SELECT id, title, description, subcategory_name FROM youdo_tasks "
                            "WHERE id NOT IN (SELECT id FROM youdo_skipped)").fetchall():
        word = blacklist_word(blacklist, row["title"], row["description"], row["subcategory_name"])
        if word:
            mark_skipped(conn, row["id"], word, started)
    conn.commit()
    skipped_ids = {row["id"] for row in conn.execute("SELECT id FROM youdo_skipped")}
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            # На Mac — Google Chrome; в контейнере (Linux arm64) Google Chrome нет, там Chromium.
            str(PROFILE), channel=os.environ.get("BROWSER_CHANNEL", "chrome"), headless=False, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            open_feed(page)  # если не вышло, первый запрос ленты сам сделает повторы
            pause(cfg["delay_feed"])

            # 1. Лента
            page_no = 1
            while True:
                if max_pages and page_no > max_pages:
                    break
                res = call_feed(page, cfg, page_no)
                items = res.get("Items") or []
                stats["total_reported"] = res.get("Total")
                stats["pages"] = page_no
                ts = now_iso()
                for item in items:
                    if item["Id"] in skipped_ids:
                        continue
                    word = blacklist_word(blacklist, item.get("Name"))
                    if word:
                        mark_skipped(conn, item["Id"], word, ts)
                        skipped_ids.add(item["Id"])
                        stats["skipped"] += 1
                        continue
                    stats["new"] += upsert_from_feed(conn, item, ts)
                stats["seen"] += len(items)
                conn.commit()
                if page_no % 10 == 0:
                    log(f"YouDo: страница {page_no}, задач {stats['seen']} из {stats['total_reported']}")
                if not items or page_no * (res.get("ItemsOnPage") or 50) >= (res.get("Total") or 0):
                    stats["feed_complete"] = not max_pages
                    break
                page_no += 1
                pause(cfg["delay_feed"])
            log(f"YouDo: лента пройдена, задач {stats['seen']}, новых {stats['new']}")

            # Исчезнувшие из ленты отмечаем, только если прошли ленту целиком.
            if stats["feed_complete"]:
                cur = conn.execute(
                    "UPDATE youdo_tasks SET gone_from_feed_at=? WHERE gone_from_feed_at IS NULL "
                    "AND last_seen_open < ?", (now_iso(), started))
                stats["gone"] = cur.rowcount
                conn.commit()

            # 2. Подробности по новым задачам (сначала самые свежие)
            rows = conn.execute(
                "SELECT id FROM youdo_tasks WHERE detail_fetched_at IS NULL "
                "AND id NOT IN (SELECT id FROM youdo_skipped) ORDER BY id DESC LIMIT ?",
                (cfg["max_new_details"] if not max_pages else 5,)).fetchall()
            for r in rows:
                pause(cfg["delay_task"])
                d = fetch_task(page, r["id"])
                ts = now_iso()
                if d:
                    save_detail(conn, run_id, d, ts, "detail_fetched_at")
                    # В описании или подкатегории может найтись слово, которого не было в названии.
                    word = blacklist_word(blacklist, d["description"], d["subcategory_name"])
                    if word:
                        mark_skipped(conn, r["id"], word, ts)
                        stats["skipped"] += 1
                else:
                    conn.execute("UPDATE youdo_tasks SET detail_fetched_at=?, status_code='not_found' "
                                 "WHERE id=?", (ts, r["id"]))
                conn.commit()
                stats["details"] += 1
                if stats["details"] % 25 == 0:
                    log(f"YouDo: подробностей {stats['details']} из {len(rows)}")

            # 3. Отклики через сутки: задачи в ленте, у которых нет снимка откликов старше суток с момента создания
            rows = conn.execute(
                "SELECT t.id FROM youdo_tasks t WHERE t.gone_from_feed_at IS NULL AND t.created_at IS NOT NULL "
                "AND t.status_code IS NOT 'not_found' "
                "AND julianday('now') - julianday(t.created_at) >= 1 "
                "AND t.id NOT IN (SELECT id FROM youdo_skipped) "
                "AND NOT EXISTS (SELECT 1 FROM youdo_snapshots s WHERE s.task_id = t.id "
                "AND s.offers_count IS NOT NULL AND julianday(s.seen_at) - julianday(t.created_at) >= 1) "
                "ORDER BY t.id LIMIT ?", (cfg["max_rechecks"] if not max_pages else 5,)).fetchall()
            for r in rows:
                pause(cfg["delay_task"])
                d = fetch_task(page, r["id"])
                ts = now_iso()
                if d:
                    save_detail(conn, run_id, d, ts, "detail_fetched_at")
                else:
                    conn.execute("UPDATE youdo_tasks SET detail_fetched_at=?, status_code='not_found' "
                                 "WHERE id=?", (ts, r["id"]))
                conn.commit()
                stats["rechecked"] += 1

            # 4. Чем кончились исчезнувшие задачи
            rows = conn.execute(
                "SELECT id FROM youdo_tasks WHERE gone_from_feed_at IS NOT NULL AND final_checked_at IS NULL "
                "AND id NOT IN (SELECT id FROM youdo_skipped) ORDER BY gone_from_feed_at LIMIT ?", (cfg["max_final_checks"],)).fetchall()
            for r in rows:
                pause(cfg["delay_task"])
                d = fetch_task(page, r["id"])
                ts = now_iso()
                if d:
                    save_detail(conn, run_id, d, ts, "final_checked_at")
                else:
                    conn.execute("UPDATE youdo_tasks SET final_checked_at=?, status_code='not_found' "
                                 "WHERE id=?", (ts, r["id"]))
                conn.commit()
                stats["final_checked"] += 1
        except Blocked as e:
            status = f"blocked: {e}"
            notify("YouDo", f"Сбор остановлен: {e}")
        except KeyboardInterrupt:
            status = "interrupted"
        finally:
            ctx.close()
    conn.execute("UPDATE runs SET finished_at=?, status=?, stats=? WHERE id=?",
                 (now_iso(), status, json.dumps(stats), run_id))
    conn.commit()
    log(f"YouDo: готово, {stats}, статус {status}")
    return stats
