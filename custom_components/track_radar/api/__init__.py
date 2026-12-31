"""Read-only client for the SoundCloud API. Does not import Home Assistant."""

from .auth import TokenManager
from .budget import LikesBudget, LikesBudgetError
from .client import RadarClient
from .exceptions import ApiError, AuthError, NotFoundError, RateLimitedError
from .models import (
    Account,
    CommentMark,
    CommentText,
    FoundAccount,
    FoundPlaylist,
    FoundSet,
    FoundTrack,
    Listing,
    Profile,
    Track,
    TrackPage,
)
from .tags import parse_tag_list

__all__ = [
    "Account",
    "ApiError",
    "AuthError",
    "CommentMark",
    "CommentText",
    "FoundAccount",
    "FoundPlaylist",
    "FoundSet",
    "FoundTrack",
    "LikesBudget",
    "LikesBudgetError",
    "Listing",
    "NotFoundError",
    "Profile",
    "RadarClient",
    "RateLimitedError",
    "TokenManager",
    "Track",
    "TrackPage",
    "parse_tag_list",
]
