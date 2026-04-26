# Architecture

Проект приведен к новой структуре из `ТЗ_СПО/message.txt`.

## Backend

- `app/main.py` — точка входа FastAPI.
- `app/config.py` — ENV и настройки приложения.
- `app/api/auth.py` — auth boundary, Telegram auth compatibility, Google OAuth stub.
- `app/api/news.py` — лента, детали новости, источники, запуск парсера и media debug compatibility.
- `app/api/user.py` — профиль, настройки, пользовательские события.
- `app/api/onboarding.py` — первичная персонализация и пресеты.
- `app/api/health.py` — status endpoint.
- `app/core/` — db, cache, security, logger, scheduler.
- `app/models/` — users, news, source, user preferences, user events.
- `app/schemas/` — DTO для auth/news/user/common.
- `app/services/` — parser, AI, feed, user, source, analytics services.
- `app/parsers/` — общий parser boundary, RSS/site/Telegram wrappers, `sources.json`.
- `app/ai/gemma_client.py` и `app/ai/prompts/` — AI boundary и промпты.
- `app/utils/` — text/dates/validators/helpers.

Старые рабочие модули `app/ingestion`, `app/processing`, `app/ranking`, `app/personalization`
оставлены как внутренний implementation layer, чтобы не ломать Telegram/RSS pipeline, dedup,
media selector и персональную ленту.

## Frontend

`frontend/` содержит Next.js-структуру:

- `pages/index.tsx`
- `pages/login.tsx`
- `pages/onboarding.tsx`
- `pages/feed.tsx`
- `pages/profile.tsx`
- `components/Header.tsx`
- `components/NewsCard.tsx`
- `components/TopicSelector.tsx`
- `components/Loader.tsx`

Текущий FastAPI также продолжает отдавать MVP-страницу `/` из
`app/frontend/minimal_feed_page.html`, чтобы локальная демонстрация работала без Node.

## Pipeline

1. Parser service запускает RSS/Telegram сбор.
2. Raw posts сохраняются как `Article`.
3. Processing очищает HTML/мусор, дедуплицирует, кластеризует, суммаризирует, классифицирует.
4. Media selector оценивает candidates и сохраняет одну lead image через `selected_media_id`.
5. Feed service возвращает персональную ленту с учетом profile/events.
