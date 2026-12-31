"""Constants of the ABC Listen provider."""

from __future__ import annotations

CONF_API_KEY = "api_key"
CONF_LOGIN_TOKEN = "login_token"  # noqa: S105 - the name of a setting
CONF_STATE = "state"
CONF_UID = "uid"

# ABC has separate streams of some national stations for four states, under an id with this
# city or state behind it; the other states hear the one of New South Wales
STATES: dict[str, tuple[str, str] | None] = {
    "nsw": None,
    "qld": ("BRISBANE", "QLD"),
    "sa": ("ADELAIDE", "SA"),
    "nt": ("DARWIN", "NT"),
    "wa": ("PERTH", "WA"),
}
CITY_STATIONS = {"CLASSIC", "DOUBLEJ", "TRIPLEJ"}
STATE_STATIONS = {"KIDSLISTEN", "RN"}

# a public podcast ("Imagine This"), used to try the API key at setup
CHECK_SHOW_ID = "9333676"
