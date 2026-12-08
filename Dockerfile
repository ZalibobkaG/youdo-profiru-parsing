FROM python:3.12-slim-bookworm

ENV TZ=Europe/Moscow PYTHONUNBUFFERED=1 BROWSER_CHANNEL=chromium
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 xvfb tzdata \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

COPY . .

# YouDo нужен браузер с окном: в контейнере окно рисуется на виртуальном экране Xvfb.
ENTRYPOINT ["/app/docker-entrypoint.sh"]
