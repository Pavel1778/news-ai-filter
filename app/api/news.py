from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import articles, debug, feed, news as legacy_news, parser, recommendations, sources


router = APIRouter(tags=["news"])
router.include_router(articles.router)
router.include_router(feed.router)
router.include_router(legacy_news.router)
router.include_router(parser.router)
router.include_router(parser.admin_router)
router.include_router(sources.router)
router.include_router(recommendations.router)
router.include_router(debug.router)
