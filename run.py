"""Точка входа.

  .venv/bin/python run.py profi [--limit N]   # каталог Профи (раз в сутки или неделю)
  .venv/bin/python run.py youdo [--limit N]   # лента YouDo (раз в 1–3 часа)
  .venv/bin/python run.py export              # отчёты в CSV и Google Таблицу
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["profi", "youdo", "export"])
    ap.add_argument("--limit", type=int, default=None, help="ограничить число страниц (для теста)")
    args = ap.parse_args()
    if args.what == "profi":
        from collectors import profi_catalog
        profi_catalog.run(limit=args.limit)
    elif args.what == "youdo":
        from collectors import youdo
        youdo.run(limit=args.limit)
    else:
        from analytics import export
        export.run()


if __name__ == "__main__":
    main()
