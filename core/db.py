"""SQLite-хранилище. Одна база data/market.db для всех источников."""
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "market.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT,
    stats TEXT
);

-- Задачи YouDo. Персональные данные заказчика не храним;
-- координаты округлены до ~1 км.
CREATE TABLE IF NOT EXISTS youdo_tasks (
    id INTEGER PRIMARY KEY,
    title TEXT,
    description TEXT,
    category_flag TEXT,
    category_name TEXT,
    subcategory_code TEXT,
    subcategory_name TEXT,
    price_amount INTEGER,
    budget_text TEXT,
    budget_max INTEGER,
    price_range TEXT,
    is_sbr INTEGER,
    is_b2b INTEGER,
    is_virtual INTEGER,
    is_regular INTEGER,
    is_vacancy INTEGER,
    locality TEXT,
    lat REAL,
    lng REAL,
    created_at TEXT,
    need_begin_at TEXT,
    first_seen TEXT NOT NULL,
    last_seen_open TEXT,
    gone_from_feed_at TEXT,
    detail_fetched_at TEXT,
    final_checked_at TEXT,
    status_code TEXT,
    is_open INTEGER,
    is_in_process INTEGER,
    is_finished INTEGER,
    is_closed INTEGER,
    is_undone INTEGER,
    has_executor INTEGER,
    offers_count INTEGER,
    view_count INTEGER,
    insufficient_executors INTEGER
);
CREATE INDEX IF NOT EXISTS ix_youdo_tasks_cat ON youdo_tasks(category_name, subcategory_name);
CREATE INDEX IF NOT EXISTS ix_youdo_tasks_gone ON youdo_tasks(gone_from_feed_at, final_checked_at);

-- Задачи из чёрного списка (config.yaml → youdo.blacklist): не учитываются и не выгружаются.
CREATE TABLE IF NOT EXISTS youdo_skipped (
    id INTEGER PRIMARY KEY,
    word TEXT NOT NULL,
    skipped_at TEXT NOT NULL
);

-- Снимок задачи в ленте на каждом прогоне: как растут отклики.
CREATE TABLE IF NOT EXISTS youdo_snapshots (
    run_id INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    seen_at TEXT NOT NULL,
    offers_count INTEGER,
    PRIMARY KEY (run_id, task_id)
);

-- Статистика страницы услуги Профи (Москва) на дату.
CREATE TABLE IF NOT EXISTS profi_service_stats (
    date TEXT NOT NULL,
    url TEXT NOT NULL,
    grp TEXT,
    title TEXT,
    profiles_count INTEGER,
    reviews_count INTEGER,
    avg_rating REAL,
    solved_12m INTEGER,
    price_min INTEGER,
    price_max INTEGER,
    PRIMARY KEY (date, url)
);

-- Прайс подуслуг со страницы услуги Профи.
CREATE TABLE IF NOT EXISTS profi_prices (
    date TEXT NOT NULL,
    page_url TEXT NOT NULL,
    name TEXT NOT NULL,
    link TEXT,
    price_from INTEGER,
    price_to INTEGER,
    unit TEXT,
    PRIMARY KEY (date, page_url, name)
);

-- Очередь страниц услуг Профи (найденные ссылки).
CREATE TABLE IF NOT EXISTS profi_pages (
    url TEXT PRIMARY KEY,
    grp TEXT,
    discovered_at TEXT,
    last_fetched TEXT,
    last_status INTEGER
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=60)  # YouDo и Профи пишут в базу одновременно
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn
