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
