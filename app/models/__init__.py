from app.models.news import Article, DedupCluster, MediaAsset
from app.models.preferences import UserPreference
from app.models.source import Source
from app.models.user import User
from app.models.user_events import UserEvent

__all__ = [
    "Article",
    "DedupCluster",
    "MediaAsset",
    "Source",
    "User",
    "UserEvent",
    "UserPreference",
]
