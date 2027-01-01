"""Constants for Track Radar."""

import logging
from typing import Final

DOMAIN: Final = "track_radar"
LOGGER = logging.getLogger(__package__)

CONF_CLIENT_ID: Final = "client_id"
CONF_CLIENT_SECRET: Final = "client_secret"
CONF_PROFILE_URL: Final = "profile_url"
CONF_USER_URN: Final = "user_urn"

CONF_UPDATE_HOURS: Final = "update_hours"
CONF_MAX_TRACK_MINUTES: Final = "max_track_minutes"
CONF_EXCLUDED_WORDS: Final = "excluded_words"

DEFAULT_UPDATE_HOURS: Final = 6
DEFAULT_MAX_TRACK_MINUTES: Final = 15
DEFAULT_EXCLUDED_WORDS: Final = ("set", "sets", "djset", "liveset")

STORAGE_VERSION: Final = 1

# Supporters
CONF_KNOWN_FOLLOWERS: Final = "known_followers"
CONF_SUPERFAN_TRACKS: Final = "superfan_tracks"
CONF_EXCLUDED_ACCOUNTS: Final = "excluded_accounts"
CONF_RETENTION_DAYS: Final = "retention_days"

DEFAULT_KNOWN_FOLLOWERS: Final = 5000
DEFAULT_SUPERFAN_TRACKS: Final = 2
DEFAULT_RETENTION_DAYS: Final = 90

# How long a supporter counts as new on the dashboard.
NEW_DAYS: Final = 7
EVENT_NEW_SUPPORTERS: Final = "new_supporters"
EVENT_NEW_NUMBERS: Final = "new_numbers"
EVENT_MILESTONE: Final = "release_milestone"
EVENT_WEEKLY: Final = "weekly_review"
EVENT_PLAYED: Final = "played"
SIGNAL_PLAYED: Final = "track_radar_played"

# Scene
MODEL_TRACK: Final = "Track"
MODEL_SET: Final = "DJ set"

CONF_YOUTUBE_KEY: Final = "youtube_key"
CONF_YOUTUBE_CHANNELS: Final = "youtube_channels"
CONF_YOUTUBE_REMOVE: Final = "youtube_remove"

CONF_SHARE_PAGE: Final = "share_page"
CONF_SCENE_TERMS: Final = "scene_terms"
CONF_BPM_MIN: Final = "bpm_min"
CONF_BPM_MAX: Final = "bpm_max"
CONF_SCENE_DAYS: Final = "scene_days"

DEFAULT_SCENE_TERMS: Final = ("Schranz",)
DEFAULT_BPM_MIN: Final = 150
DEFAULT_BPM_MAX: Final = 170
DEFAULT_SCENE_DAYS: Final = 180
