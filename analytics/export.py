"""Отчёты: CSV в data/exports/ и (если настроено) Google Таблица.

Листы:
- «Сводка»: последние прогоны и общие цифры.
- «YouDo категории»: спрос, бюджеты и доля невыполненных по подкатегориям за 30 дней.
- «YouDo задачи»: задачи за последние 14 дней.
- «Профи услуги»: мастера, решённые задачи за 12 мес., цены (последний снимок).
"""
from datetime import datetime, timedelta

import pandas as pd

from core.db import connect
from core.util import ROOT, load_config, log

EXPORT_DIR = ROOT / "data" / "exports"


def outcome(row) -> str:
    if row["gone_from_feed_at"] is None or pd.isna(row["gone_from_feed_at"]):
        return "в ленте"
    if row["final_checked_at"] is None or pd.isna(row["final_checked_at"]):
        return "ушла из ленты, не проверена"
    if row["status_code"] == "not_found":
        return "удалена/скрыта"
    if row["has_executor"] or row["is_in_process"] or row["is_finished"]:
        return "есть исполнитель"
    if row["is_undone"]:
        return "не выполнена"
    if row["is_closed"]:
        return "закрыта без исполнителя"
    if row["is_open"]:
        return "открыта, вне ленты"
    return "другое"


def youdo_frames(conn) -> tuple[pd.DataFrame, pd.DataFrame]:
    tasks = pd.read_sql_query("SELECT * FROM youdo_tasks WHERE id NOT IN (SELECT id FROM youdo_skipped)", conn)
    if tasks.empty:
        return tasks, tasks
    tasks["created"] = pd.to_datetime(tasks["created_at"].fillna(tasks["first_seen"]), utc=True,
                                      format="ISO8601", errors="coerce")
    tasks["budget"] = tasks["price_amount"].fillna(tasks["budget_max"])
    tasks["outcome"] = tasks.apply(outcome, axis=1)
    # Пока страница задачи не открыта, категорию берём по коду из ленты
    # (сопоставление кода и названия видно по уже открытым задачам).
    flag_names = (tasks.dropna(subset=["category_name"]).groupby("category_flag")["category_name"]
                  .agg(lambda s: s.mode().iat[0]))
    tasks["category"] = tasks["category_name"].fillna(tasks["category_flag"].map(flag_names)) \
        .fillna(tasks["category_flag"])
    tasks["subcategory"] = tasks["subcategory_name"].fillna("(не открыта)")
    now = pd.Timestamp.now(tz="UTC")
    tasks["age_h"] = (now - tasks["created"]).dt.total_seconds() / 3600

    # Время до первого отклика по снимкам со страниц задач (лента число откликов не отдаёт).
    snaps = pd.read_sql_query(
        "SELECT task_id, MIN(seen_at) first_offer_seen FROM youdo_snapshots WHERE offers_count > 0 "
        "GROUP BY task_id", conn)
    snaps["first_offer_seen"] = pd.to_datetime(snaps["first_offer_seen"], utc=True, format="ISO8601")
    tasks = tasks.merge(snaps, left_on="id", right_on="task_id", how="left")
    # Отклики через сутки: первый снимок, сделанный не раньше чем через 24 ч после создания задачи.
    offers_24h = pd.read_sql_query(
        "SELECT s.task_id, s.offers_count offers_24h FROM youdo_snapshots s JOIN youdo_tasks t ON t.id = s.task_id "
        "WHERE s.offers_count IS NOT NULL AND julianday(s.seen_at) - julianday(t.created_at) >= 1 "
        "ORDER BY s.seen_at", conn).drop_duplicates("task_id")
    tasks = tasks.merge(offers_24h, left_on="id", right_on="task_id", how="left", suffixes=("", "_24h"))
    tasks["hours_to_first_offer"] = (
        (tasks["first_offer_seen"] - tasks["created"]).dt.total_seconds() / 3600).round(1)

    recent = tasks[tasks["created"] >= now - pd.Timedelta(days=30)]
    finished = recent[~recent["outcome"].isin(["в ленте", "ушла из ленты, не проверена"])]
    old24 = recent[recent["age_h"] >= 24]

    g = recent.groupby(["category", "subcategory"])
    cats = pd.DataFrame({
        "задач за 30 дн": g.size(),
        "задач за 7 дн": g.apply(lambda x: int((x["age_h"] <= 24 * 7).sum()), include_groups=False),
        "медиана бюджета, ₽": g["budget"].median(),
        "25% бюджета, ₽": g["budget"].quantile(0.25),
        "75% бюджета, ₽": g["budget"].quantile(0.75),
        "медиана откликов": g["offers_count"].median(),
        "часов до 1-го отклика (медиана)": g["hours_to_first_offer"].median(),
    })
    cats["без откликов через 24ч, %"] = (
        old24.groupby(["category", "subcategory"])["offers_24h"]
        .apply(lambda s: round(100 * (s.dropna() == 0).mean(), 1)))
    fin = finished.groupby(["category", "subcategory"])
    cats["завершено (известен итог)"] = fin.size()
    for label in ["есть исполнитель", "закрыта без исполнителя", "не выполнена", "удалена/скрыта"]:
        cats[f"{label}, %"] = fin["outcome"].apply(lambda s, l=label: round(100 * (s == l).mean(), 1))
    cats["мало исполнителей (флаг сайта), %"] = g["insufficient_executors"].apply(
        lambda s: round(100 * s.fillna(0).mean(), 1))
    cats = cats.reset_index().sort_values("задач за 30 дн", ascending=False)

    recent14 = tasks[tasks["created"] >= now - pd.Timedelta(days=14)].sort_values("created", ascending=False)
    task_cols = {
        "id": "id", "created_at": "создана", "category": "категория", "subcategory": "подкатегория",
        "title": "название", "budget": "бюджет, ₽", "budget_text": "бюджет (текст)",
        "locality": "город", "is_sbr": "безопасная сделка", "is_b2b": "B2B",
        "offers_count": "отклики", "view_count": "просмотры", "hours_to_first_offer": "часов до 1-го отклика",
        "outcome": "итог", "description": "описание",
    }
    t = recent14[list(task_cols)].rename(columns=task_cols)
    t["описание"] = t["описание"].fillna("").str.slice(0, 500)
    t.insert(1, "ссылка", "https://youdo.com/t" + t["id"].astype(str))
    return cats, t


def profi_frame(conn) -> pd.DataFrame:
    df = pd.read_sql_query(
        "SELECT s.* FROM profi_service_stats s JOIN (SELECT url, MAX(date) d FROM profi_service_stats "
        "GROUP BY url) m ON s.url = m.url AND s.date = m.d", conn)
    if df.empty:
        return df
    df["задач на мастера за 12 мес"] = (df["solved_12m"] / df["profiles_count"].where(df["profiles_count"] > 0)).round(2)
    df = df.rename(columns={
        "date": "дата", "url": "страница", "grp": "раздел", "title": "услуга", "profiles_count": "мастеров",
        "reviews_count": "отзывов", "avg_rating": "рейтинг", "solved_12m": "решено задач за 12 мес",
        "price_min": "цена от, ₽", "price_max": "цена до, ₽"})
    df["страница"] = "https://profi.ru" + df["страница"]
    return df.sort_values("решено задач за 12 мес", ascending=False)


def summary_frame(conn) -> pd.DataFrame:
    rows = [
        ("Обновлено", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("YouDo: задач в базе", conn.execute("SELECT COUNT(*) FROM youdo_tasks WHERE id NOT IN (SELECT id FROM youdo_skipped)").fetchone()[0]),
        ("YouDo: сейчас в ленте", conn.execute(
            "SELECT COUNT(*) FROM youdo_tasks WHERE gone_from_feed_at IS NULL AND id NOT IN (SELECT id FROM youdo_skipped)").fetchone()[0]),
        ("Профи: услуг в базе", conn.execute(
            "SELECT COUNT(DISTINCT url) FROM profi_service_stats").fetchone()[0]),
    ]
    runs = conn.execute("SELECT source, started_at, finished_at, status, stats FROM runs "
                        "ORDER BY id DESC LIMIT 10").fetchall()
    rows.append(("", ""))
    rows.append(("Последние прогоны", ""))
    rows += [(f"{r['source']} {r['started_at']}", f"{r['status']} {r['stats']}") for r in runs]
    return pd.DataFrame(rows, columns=["показатель", "значение"])


def to_sheets(frames: dict[str, pd.DataFrame], cfg: dict) -> None:
    import gspread
    creds = ROOT / cfg["credentials"]
    if not cfg.get("spreadsheet_id") or not creds.exists():
        log("Google Таблица не настроена (см. README): выгрузил только CSV")
        return
    gc = gspread.service_account(filename=str(creds))
    sh = gc.open_by_key(cfg["spreadsheet_id"])
    existing = {ws.title: ws for ws in sh.worksheets()}
    for title, df in frames.items():
        values = [list(df.columns)] + df.astype(object).where(df.notna(), "").values.tolist()
        ws = existing.get(title) or sh.add_worksheet(title=title, rows=max(len(values), 10),
                                                     cols=max(len(df.columns), 5))
        ws.clear()
        ws.update(values, "A1", value_input_option="USER_ENTERED")
        ws.freeze(rows=1)
        log(f"Таблица: лист «{title}», строк {len(df)}")


def run() -> None:
    conn = connect()
    cats, tasks = youdo_frames(conn)
    frames = {
        "Сводка": summary_frame(conn),
        "YouDo категории": cats,
        "YouDo задачи": tasks,
        "Профи услуги": profi_frame(conn),
    }
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    for title, df in frames.items():
        path = EXPORT_DIR / f"{stamp} {title}.csv"
        df.to_csv(path, index=False, encoding="utf-8-sig")
    log(f"CSV сохранены в {EXPORT_DIR}")
    to_sheets(frames, load_config()["sheets"])
