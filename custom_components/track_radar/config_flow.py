"""Config flow for Track Radar."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import probatio
from yarl import URL

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    ApiError,
    AuthError,
    NotFoundError,
    Profile,
    RadarClient,
    RateLimitedError,
    TokenManager,
)
from .api.youtube import YouTubeClient, normalize_channel
from .const import (
    CONF_BPM_MAX,
    CONF_BPM_MIN,
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_EXCLUDED_ACCOUNTS,
    CONF_EXCLUDED_WORDS,
    CONF_KNOWN_FOLLOWERS,
    CONF_MAX_TRACK_MINUTES,
    CONF_PROFILE_URL,
    CONF_RETENTION_DAYS,
    CONF_SCENE_DAYS,
    CONF_SCENE_TERMS,
    CONF_SHARE_PAGE,
    CONF_SUPERFAN_TRACKS,
    CONF_UPDATE_HOURS,
    CONF_USER_URN,
    CONF_YOUTUBE_CHANNELS,
    CONF_YOUTUBE_KEY,
    CONF_YOUTUBE_REMOVE,
    DEFAULT_BPM_MAX,
    DEFAULT_BPM_MIN,
    DEFAULT_EXCLUDED_WORDS,
    DEFAULT_KNOWN_FOLLOWERS,
    DEFAULT_MAX_TRACK_MINUTES,
    DEFAULT_RETENTION_DAYS,
    DEFAULT_SCENE_DAYS,
    DEFAULT_SCENE_TERMS,
    DEFAULT_SUPERFAN_TRACKS,
    DEFAULT_UPDATE_HOURS,
    DOMAIN,
)
from .page import async_show_panel
from .youtube_coordinator import async_restart

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_TEXT_LIST = TextSelector(TextSelectorConfig(multiple=True))

CREDENTIALS = {
    probatio.Required(CONF_CLIENT_ID): TextSelector(),
    probatio.Required(CONF_CLIENT_SECRET): _PASSWORD,
}
CREDENTIALS_SCHEMA = probatio.Schema(CREDENTIALS)
USER_SCHEMA = probatio.Schema(
    {
        **CREDENTIALS,
        probatio.Required(CONF_PROFILE_URL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        ),
    }
)


def _number(minimum: int, maximum: int, unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(
        min=minimum, max=maximum, step=1, mode=NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_UPDATE_HOURS): _number(1, 24, "h"),
        probatio.Required(CONF_MAX_TRACK_MINUTES): _number(1, 600, "min"),
        probatio.Optional(CONF_EXCLUDED_WORDS, default=[]): _TEXT_LIST,
        probatio.Required(CONF_KNOWN_FOLLOWERS): _number(1, 10_000_000),
        probatio.Required(CONF_SUPERFAN_TRACKS): _number(2, 100),
        probatio.Optional(CONF_EXCLUDED_ACCOUNTS, default=[]): _TEXT_LIST,
        probatio.Required(CONF_RETENTION_DAYS): _number(1, 365, "d"),
        probatio.Optional(CONF_SCENE_TERMS, default=[]): _TEXT_LIST,
        probatio.Required(CONF_BPM_MIN, default=DEFAULT_BPM_MIN): _number(40, 300),
        probatio.Required(CONF_BPM_MAX, default=DEFAULT_BPM_MAX): _number(40, 300),
        probatio.Required(CONF_SCENE_DAYS, default=DEFAULT_SCENE_DAYS): _number(
            30, 730, "d"
        ),
        probatio.Optional(CONF_YOUTUBE_KEY): _PASSWORD,
        probatio.Optional(CONF_YOUTUBE_CHANNELS, default=[]): _TEXT_LIST,
        probatio.Optional(CONF_SHARE_PAGE, default=False): BooleanSelector(),
    }
)


# Only offered when there is a key.
REMOVE_SCHEMA = OPTIONS_SCHEMA.extend(
    {probatio.Optional(CONF_YOUTUBE_REMOVE, default=False): BooleanSelector()}
)
# Google's own channel, to try a key with.
MAX_YOUTUBE_CHANNELS = 50
YOUTUBE_TEST_CHANNEL = "@GoogleDevelopers"

DEFAULT_OPTIONS = {
    CONF_UPDATE_HOURS: DEFAULT_UPDATE_HOURS,
    CONF_MAX_TRACK_MINUTES: DEFAULT_MAX_TRACK_MINUTES,
    CONF_EXCLUDED_WORDS: list(DEFAULT_EXCLUDED_WORDS),
    CONF_KNOWN_FOLLOWERS: DEFAULT_KNOWN_FOLLOWERS,
    CONF_SUPERFAN_TRACKS: DEFAULT_SUPERFAN_TRACKS,
    CONF_EXCLUDED_ACCOUNTS: [],
    CONF_RETENTION_DAYS: DEFAULT_RETENTION_DAYS,
    CONF_SCENE_TERMS: list(DEFAULT_SCENE_TERMS),
    CONF_BPM_MIN: DEFAULT_BPM_MIN,
    CONF_BPM_MAX: DEFAULT_BPM_MAX,
    CONF_SCENE_DAYS: DEFAULT_SCENE_DAYS,
    CONF_YOUTUBE_CHANNELS: [],
    CONF_SHARE_PAGE: False,
}
# These take effect without a reload.
LIVE_OPTIONS = {CONF_YOUTUBE_CHANNELS, CONF_SHARE_PAGE}


def _need_reload(options: Mapping[str, Any]) -> dict[str, Any]:
    """Return the settings that only take effect after a reload."""
    return {key: value for key, value in options.items() if key not in LIVE_OPTIONS}


def _clean_option(value: Any) -> bool | int | list[str]:
    """Return whole numbers and lists without blanks and duplicates."""
    if isinstance(value, bool):
        return value
    if isinstance(value, list):
        words = (word.strip() for word in value)
        return list(dict.fromkeys(word for word in words if word))
    return int(value)


def normalize_profile_url(value: str) -> str | None:
    """Return the clean profile URL, or None when it cannot be one."""
    value = value.strip()
    try:
        url = URL(value if "://" in value else f"https://{value}")
    except ValueError:
        return None
    parts = [part for part in url.path.split("/") if part]
    if (
        url.scheme not in ("http", "https")
        or url.host not in ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com")
        or len(parts) != 1
    ):
        return None
    return f"https://soundcloud.com/{parts[0]}"


async def _async_fetch_profile(
    hass: HomeAssistant,
    user_input: Mapping[str, Any],
    *,
    profile_url: str | None = None,
    user_urn: str = "",
) -> tuple[Profile | None, dict[str, str]]:
    """Check the credentials by fetching the profile."""
    session = async_get_clientsession(hass)
    client = RadarClient(
        session,
        TokenManager(
            session,
            user_input[CONF_CLIENT_ID].strip(),
            user_input[CONF_CLIENT_SECRET].strip(),
        ),
    )
    try:
        if profile_url:
            return await client.async_resolve_profile(profile_url), {}
        return await client.async_get_profile(user_urn), {}
    except AuthError:
        return None, {"base": "invalid_auth"}
    except RateLimitedError:
        return None, {"base": "rate_limited"}
    except NotFoundError:
        return None, {CONF_PROFILE_URL if profile_url else "base": "profile_not_found"}
    except ApiError:
        return None, {"base": "cannot_connect"}


async def _async_check_youtube_key(hass: HomeAssistant, key: str) -> str | None:
    """Try a key with one request. Return what is wrong, if anything."""
    client = YouTubeClient(async_get_clientsession(hass), key)
    try:
        await client.async_get_channel(YOUTUBE_TEST_CHANNEL)
    except AuthError:
        return "youtube_key_rejected"
    except NotFoundError, RateLimitedError:
        # The key was accepted.
        return None
    except ApiError:
        return "youtube_unreachable"
    return None


class TrackRadarConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle setup, reauthentication and new credentials."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> TrackRadarOptionsFlow:
        """Return the options flow."""
        return TrackRadarOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the credentials and the profile."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = normalize_profile_url(user_input[CONF_PROFILE_URL])
            if url is None:
                errors[CONF_PROFILE_URL] = "invalid_url"
            else:
                profile, errors = await _async_fetch_profile(
                    self.hass, user_input, profile_url=url
                )
                if profile:
                    await self.async_set_unique_id(profile.urn)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=profile.username,
                        data={
                            CONF_CLIENT_ID: user_input[CONF_CLIENT_ID].strip(),
                            CONF_CLIENT_SECRET: user_input[CONF_CLIENT_SECRET].strip(),
                            CONF_USER_URN: profile.urn,
                        },
                    )
        # Never send the secret back to the browser.
        suggested = {
            key: value
            for key, value in (user_input or {}).items()
            if key != CONF_CLIENT_SECRET
        }
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials after they were rejected."""
        return await self._async_step_credentials(
            "reauth_confirm", self._get_reauth_entry(), user_input
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user change the credentials at any time."""
        return await self._async_step_credentials(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def _async_step_credentials(
        self, step_id: str, entry: ConfigEntry, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            profile, errors = await _async_fetch_profile(
                self.hass, user_input, user_urn=entry.data[CONF_USER_URN]
            )
            if profile:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        key: user_input[key].strip()
                        for key in (CONF_CLIENT_ID, CONF_CLIENT_SECRET)
                    },
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA,
                {CONF_CLIENT_ID: (user_input or entry.data)[CONF_CLIENT_ID]},
            ),
            errors=errors,
        )


class TrackRadarOptionsFlow(OptionsFlowWithReload):
    """Change the settings. Saving reloads the integration."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the settings."""
        errors: dict[str, str] = {}
        entry = self.config_entry
        has_key = CONF_YOUTUBE_KEY in entry.data
        if user_input is not None:
            # The key is kept with the other credentials and never shown again.
            key = user_input.pop(CONF_YOUTUBE_KEY, "").strip()
            remove = user_input.pop(CONF_YOUTUBE_REMOVE, False)
            options = {k: _clean_option(v) for k, v in user_input.items()}
            channels = [
                normalize_channel(name) for name in options[CONF_YOUTUBE_CHANNELS]
            ]
            if options[CONF_BPM_MIN] > options[CONF_BPM_MAX]:
                errors[CONF_BPM_MAX] = "invalid_bpm_range"
            if None in channels:
                errors[CONF_YOUTUBE_CHANNELS] = "invalid_channel"
            elif len(channels) > MAX_YOUTUBE_CHANNELS:
                errors[CONF_YOUTUBE_CHANNELS] = "too_many_channels"
            if (
                not errors
                and key
                and (problem := await _async_check_youtube_key(self.hass, key))
            ):
                errors[CONF_YOUTUBE_KEY] = problem
            if not errors:
                options[CONF_YOUTUBE_CHANNELS] = list(dict.fromkeys(channels))
                data = dict(entry.data)
                if key:
                    data[CONF_YOUTUBE_KEY] = key
                elif remove:
                    data.pop(CONF_YOUTUBE_KEY, None)
                # A setting that was never saved has its default, a cleared one is
                # missing in both.
                same = _need_reload(options) in (
                    _need_reload(entry.options),
                    _need_reload({**DEFAULT_OPTIONS, **entry.options}),
                )
                if entry.state is ConfigEntryState.LOADED and same:
                    # A reload would interrupt the searches at SoundCloud, and they
                    # may only start once an hour.
                    youtube = data != entry.data or options[
                        CONF_YOUTUBE_CHANNELS
                    ] != entry.options.get(CONF_YOUTUBE_CHANNELS, [])
                    self.hass.config_entries.async_update_entry(
                        entry, data=data, options=options
                    )
                    if youtube:
                        await async_restart(self.hass, entry)
                    await async_show_panel(self.hass)
                else:
                    self.hass.config_entries.async_update_entry(entry, data=data)
                return self.async_create_entry(data=options)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                REMOVE_SCHEMA if has_key else OPTIONS_SCHEMA,
                user_input or {**DEFAULT_OPTIONS, **entry.options},
            ),
            errors=errors,
        )
