# work-parsing

Парсинг рынка услуг Москвы с Профи.ру и YouDo с автоматическим сохранением в Google Таблицу.

Собираемые данные:

- количество заданий по категориям и подкатегориям;
- бюджеты заказчиков на YouDo и цены мастеров на Профи;
- число откликов на задание, доля заданий без откликов через сутки;
- число мастеров в каждой услуге на Профи и решённых задач за 12 месяцев;
- итог задания: есть исполнитель, закрыто без исполнителя, не выполнено, удалено.

Данные обновляются по расписанию и выгружаются в Google Таблицу для дальнейшего анализа,
например нейросетью.

## Запуск (Docker)

Подготовка (один раз):

```bash
cd work-parsing
cp config.yaml.example config.yaml
```

Для выгрузки в Google Таблицу положить ключ в `secrets/google-service-account.json` и вписать ID таблицы
в `config.yaml` (см. ниже). `config.yaml` и `secrets/` в репозиторий не попадают.

Сборка образа и запуск:

```bash
docker build -t work-parsing .
docker run -d --init --name work-parsing-loop \
  -v "$PWD/data:/app/data" -v "$PWD/secrets:/app/secrets" -v "$PWD/config.yaml:/app/config.yaml:ro" \
  --entrypoint /app/docker-loop.sh work-parsing
```

Контейнер работает по кругу: YouDo и выгрузка раз в час, Профи и выгрузка раз в сутки.
Данные лежат в `data/market.db`, CSV — в `data/exports/`. Изменения `config.yaml` подхватываются
со следующего прогона, пересобирать образ не нужно.

Логи и остановка:

```bash
docker logs -f work-parsing-loop
docker stop work-parsing-loop && docker rm work-parsing-loop
```

После изменения кода: остановить контейнер, заново `docker build` и `docker run`.

Пока контейнер работает, не открывайте `data/market.db` программами с компьютера (sqlite3, DB Browser
и т. п.): база может повредиться. Читать её можно изнутри контейнера через `docker exec work-parsing-loop ...`.

## Что собирается

**YouDo** (`youdo_tasks`, `youdo_snapshots`): каждая открытая задача в радиусе 50 км от центра Москвы.
Категория и подкатегория, бюджет, дата создания, отклики, просмотры. Когда задача пропадает из ленты,
скрипт ещё раз открывает её и записывает итог: есть исполнитель / закрыта без исполнителя / не выполнена / удалена.
Имена, контакты и точные адреса заказчиков не сохраняются (координаты округлены до ~1 км).

**Профи** (`profi_service_stats`, `profi_prices`): по каждой странице услуги в Москве число мастеров, отзывов,
рейтинг, «решено задач за 12 месяцев», цены от и до, прайс подуслуг. Сами заказы Профи публично не видны.

## Отчёты

| Лист | Что внутри |
|---|---|
| Сводка | объём базы и последние прогоны |
| YouDo категории | по подкатегориям за 30 дней: число задач, бюджет (медиана, квартили), отклики, время до первого отклика, доля без откликов через 24 ч, доли итогов |
| YouDo задачи | все задачи за 14 дней со ссылками |
| Профи услуги | мастера, решено задач за 12 мес., задач на мастера, цены |

## Google Таблица: настройка (один раз, 10 минут)

1. Зайти на [console.cloud.google.com](https://console.cloud.google.com) и создать проект (любое имя).
2. **APIs & Services → Library**: включить **Google Sheets API** и **Google Drive API**.
3. **APIs & Services → Credentials → Create credentials → Service account**: создать аккаунт (роль не нужна).
4. Открыть созданный аккаунт → **Keys → Add key → JSON**. Скачанный файл положить сюда:
   `secrets/google-service-account.json` (как он устроен — см. `secrets/google-service-account.json.example`).
5. Создать пустую Google Таблицу. Нажать «Поделиться» и выдать права **редактора** на email сервисного
   аккаунта (вида `...@...iam.gserviceaccount.com`, он есть в JSON-файле в поле `client_email`).
6. Скопировать ID таблицы из адреса `docs.google.com/spreadsheets/d/<ID>/edit` в `config.yaml` → `sheets.spreadsheet_id`.

После этого каждая выгрузка будет перезаписывать листы таблицы свежими данными.

## Файлы

```
run.py                     точка входа
config.yaml.example        образец настроек (радиус, паузы, лимиты, таблица) → скопировать в config.yaml
collectors/youdo.py        лента YouDo + итоги задач (Chrome через Playwright)
collectors/profi_catalog.py страницы услуг Профи (httpx)
analytics/export.py        отчёты → CSV и Google Таблица
core/db.py                 схема SQLite (data/market.db)
tools/recon_*.py           скрипты разведки
```
# youdo-profiry-parsing
