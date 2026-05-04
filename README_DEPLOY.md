# PixelNews Production Deployment

## 1. VPS

Подойдёт Ubuntu 22.04/24.04 VPS с 2 CPU, 2-4 GB RAM и 20+ GB SSD. Откройте порты `22`, `80` и, после настройки TLS, `443`.

## 2. Docker

```bash
sudo apt update
sudo apt install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
newgrp docker
docker compose version
```

## 3. Project

```bash
git clone <repo-url> pixelnews
cd pixelnews
cp .env.production.example .env.production
mkdir -p data/media data/telegram_sessions
```

Заполните `.env.production`: `POSTGRES_PASSWORD`, `DATABASE_URL`, `SECRET_KEY`, `FRONTEND_URL`, `BACKEND_URL`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, `TELEGRAM_PHONE`.

Для одного домена оставьте:

```env
NEXT_PUBLIC_API_URL=/api
```

Для отдельного API-домена укажите:

```env
NEXT_PUBLIC_API_URL=https://api.example.com
```

Не коммитьте `.env.production`, `data/telegram_sessions` и `data/media`.

## 4. Start

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

Backend сам выполняет:

```bash
alembic upgrade head
```

Ручной запуск миграций при необходимости:

```bash
docker compose -f docker-compose.prod.yml exec backend alembic upgrade head
```

## 5. Seed Sources

Добавляются только источники, без demo/mock articles:

```bash
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.seed_sources
```

## 6. Telegram Login

File session хранится в `./data/telegram_sessions:/app/sessions`.

```bash
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.telegram_login
```

Введите код Telegram и 2FA password, если он включён. Полный номер телефона и `api_hash` в логах не печатаются.

Если используете StringSession, положите значение в `TELEGRAM_SESSION_STRING`. Если переменная пустая, используется file session `TELEGRAM_SESSION_NAME=/app/sessions/pixelnews`.

## 7. Parser

Ручной запуск:

```bash
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.run_parser --period last_24h
```

HTTP-запуск:

```bash
curl -X POST http://your-server/api/admin/parser/run \
  -H 'content-type: application/json' \
  -d '{"period":"last_24h"}'
```

Scheduler запускает parser каждые `PARSER_SCHEDULE_MINUTES` минут. Worker постоянно обрабатывает raw articles и media.

## 8. Checks

```bash
curl http://your-server/health
curl http://your-server/api/debug/db-status
curl http://your-server/api/debug/parser-status
curl http://your-server/api/debug/telegram-status
```

Frontend: откройте `http://your-server/`. Лента должна брать данные из backend через `/api`, а не через `localhost`.

## 9. Logs

```bash
docker compose -f docker-compose.prod.yml logs -f backend
docker compose -f docker-compose.prod.yml logs -f worker
docker compose -f docker-compose.prod.yml logs -f scheduler
docker compose -f docker-compose.prod.yml logs -f postgres
docker compose -f docker-compose.prod.yml logs -f nginx
```

## 10. Restart

```bash
docker compose -f docker-compose.prod.yml restart backend worker scheduler frontend nginx
docker compose -f docker-compose.prod.yml up -d
```

PostgreSQL данные лежат в named volume `postgres_data`. Redis данные лежат в `redis_data`. Media лежат в `./data/media`. Telegram session лежит в `./data/telegram_sessions`.

## 11. If Telegram Session Fails

1. Проверьте `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, `TELEGRAM_PHONE`.
2. Проверьте статус:

```bash
curl http://your-server/api/debug/telegram-status
```

3. Переавторизуйтесь:

```bash
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.telegram_login
```

4. Если сессия повреждена, остановите контейнеры, удалите только файлы в `data/telegram_sessions`, затем авторизуйтесь заново.

## 12. If Parser Collects Nothing

1. Проверьте источники:

```bash
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.seed_sources
curl http://your-server/api/debug/db-status
```

2. Проверьте Telegram:

```bash
curl http://your-server/api/debug/telegram-status
```

3. Запустите parser вручную и смотрите ошибки:

```bash
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.run_parser --period last_24h
docker compose -f docker-compose.prod.yml logs -f scheduler
```

4. Проверьте последнюю ошибку:

```bash
curl http://your-server/api/debug/parser-status
```

## 13. Production Command Summary

```bash
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec backend alembic upgrade head
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.seed_sources
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.telegram_login
docker compose -f docker-compose.prod.yml exec backend python -m app.commands.run_parser --period last_24h
```
