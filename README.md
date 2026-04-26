# News AI Filter MVP

Backend MVP for news filtering with the updated `ТЗ_СПО/message.txt` architecture: FastAPI API layer, core/services/parsers separation, RSS + Telegram ingestion, AI filtering, media candidate scoring, deduplication, ranking, personalization, and a Next.js frontend scaffold.

## What is included

- FastAPI app with `/articles`, `/sources`, `/parser/run`, Telegram auth endpoints, and media debug endpoints.
- SQLAlchemy models for sources, articles, media assets, clusters, users, and preferences.
- RSS parser for media outlets while Telegram API access is postponed.
- Telethon parser layer that uses a user Telegram account, not bot API.
- Rule-based MVP AI interfaces for summary, topic, importance, and image relevance.
- Media selector that records why each image was selected or rejected.
- Deduplication by normalized text hash and title similarity.
- Clustered feed: one event becomes one visible news post.
- Diverse default feed: broad view caps repeated topics, while a selected topic shows more items.
- Thesis compression and basic source-based fact checking.
- User instruction filtering through a rule-based fallback or optional neural provider.
- User-selected summary volume: short, medium, or detailed.
- Clickbait scoring and default clickbait removal in the feed.
- Minimal frontend at `/` for feed filtering and media debug checks.
- Next.js scaffold in `frontend/` with login, onboarding, feed, and profile pages.
- Docker Compose with app, worker, PostgreSQL, and Redis.

## Local run without Docker

```bash
py -m pip install -r requirements.txt
py -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`.

Optional Next.js client scaffold:

```bash
cd frontend
npm install
npm run dev
```

The local `.env` uses SQLite. `/parser/run` collects RSS news without Telegram credentials.

## Docker run

```bash
docker compose up --build
```

Open `http://127.0.0.1:8000`.

## Telegram setup

Fill these values in `.env` or Docker environment:

```env
TELEGRAM_API_ID=
TELEGRAM_API_HASH=
TELEGRAM_PHONE=
TELEGRAM_PASSWORD=
TELEGRAM_SESSION_NAME=news_ai_filter
```

Session files are ignored by git. Do not commit `.env`, `*.session`, phone numbers, API hashes, or Telegram session journals.

## Main API

- `POST /auth/telegram/start`
- `POST /auth/telegram/confirm`
- `GET /sources`
- `POST /sources`
- `PATCH /sources/{id}`
- `POST /parser/run`
- `GET /articles`
- `GET /articles/{id}`
- `GET /debug/articles/{id}/media`
- `POST /articles/{id}/media/select`

## Tests

```bash
py -m pytest app/tests
```

## Optional AI filtering

Default filtering is local and rule based. To connect a neural provider, set:

```env
AI_FILTER_PROVIDER=ollama
AI_FILTER_BASE_URL=http://127.0.0.1:11434
AI_FILTER_MODEL=llama3.1
```

or an OpenAI-compatible endpoint:

```env
AI_FILTER_PROVIDER=openai_compatible
AI_FILTER_BASE_URL=https://api.openai.com/v1
AI_FILTER_API_KEY=
AI_FILTER_MODEL=gpt-4o-mini
```
