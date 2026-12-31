"""Setup flow of the ABC Listen provider: sign in once and keep only the session."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

import aiohttp
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import ConfigEntryType
from music_assistant_models.errors import LoginFailed, MusicAssistantError

from music_assistant.constants import CONF_PASSWORD, CONF_USERNAME, MASS_LOGGER_NAME
from music_assistant.helpers.aiohttp_client import create_clientsession
from music_assistant.models.setup_flow import SetupFlowError

from .client import AbcClient, ApiKeyRefused
from .constants import (
    CHECK_SHOW_ID,
    CONF_API_KEY,
    CONF_LOGIN_TOKEN,
    CONF_STATE,
    CONF_UID,
    STATES,
)

if TYPE_CHECKING:
    from music_assistant.models.setup_flow import SetupSession

LOGGER = logging.getLogger(f"{MASS_LOGGER_NAME}.abc_listen")
# The labels repeat strings.json. The server reads that file only for a provider from the
# community catalog, not for one that the installer app copies into it.
_STATE_NAMES = {
    "nsw": "New South Wales, ACT, Victoria or Tasmania",
    "qld": "Queensland",
    "sa": "South Australia",
    "nt": "Northern Territory",
    "wa": "Western Australia",
}
ENTRIES = (
    ConfigEntry(
        key=CONF_USERNAME,
        type=ConfigEntryType.STRING,
        required=True,
        label="Email",
        description="The email address of your ABC account.",
    ),
    ConfigEntry(
        key=CONF_PASSWORD,
        type=ConfigEntryType.SECURE_STRING,
        required=True,
        label="Password",
        description="Used once to sign in. It is not stored.",
    ),
    ConfigEntry(
        key=CONF_API_KEY,
        type=ConfigEntryType.SECURE_STRING,
        required=True,
        label="API key",
        description="The key the ABC Listen app sends with its requests. "
        "The documentation of this provider explains where to find it.",
    ),
    ConfigEntry(
        key=CONF_STATE,
        type=ConfigEntryType.STRING,
        required=True,
        label="Your state",
        description="Picks the local stream of triple j, Double J, Classic, Radio National "
        "and Kids listen.",
        options=[ConfigValueOption(value=state, title=_STATE_NAMES[state]) for state in STATES],
    ),
)
INVALID_KEY = "ABC refused the API key. Check it, or look for a newer one."
INVALID_LOGIN = (
    "ABC did not accept this sign-in. Check your email and password before trying again."
)
CANNOT_CONNECT = "ABC could not be reached, or gave an unexpected answer."


async def run_setup(session: SetupSession) -> None:
    """
    Sign in and create or update the provider.

    :param session: The setup session driving the flow.
    """
    errors: dict[str, str | SetupFlowError] | None = None
    known = dict(session.context.setup_data)
    while True:
        entries = [replace(entry, value=known.get(entry.key, entry.value)) for entry in ENTRIES]
        values = await session.form(entries, step_id="user", errors=errors, last_step=True)
        known = {
            CONF_USERNAME: str(values[CONF_USERNAME]).strip(),
            CONF_API_KEY: str(values[CONF_API_KEY]).strip(),
            CONF_STATE: values[CONF_STATE],
        }
        try:
            uid, login_token = await _sign_in(
                session,
                str(known[CONF_API_KEY]),
                str(known[CONF_USERNAME]),
                str(values[CONF_PASSWORD]),
            )
            await session.finish({**known, CONF_UID: uid, CONF_LOGIN_TOKEN: login_token})
        except SetupFlowError as err:
            errors = {"base": err}
        except ApiKeyRefused:
            errors = {"base": INVALID_KEY}
        except LoginFailed:
            errors = {"base": INVALID_LOGIN}
        except MusicAssistantError:
            errors = {"base": CANNOT_CONNECT}
        else:
            return


async def _sign_in(
    session: SetupSession, api_key: str, email: str, password: str
) -> tuple[str, str]:
    """Return the user id and session, after trying the API key."""
    async with create_clientsession(
        session.mass, cookie_jar=aiohttp.DummyCookieJar()
    ) as http_session:
        client = AbcClient(http_session, LOGGER, api_key)
        # the key first, so that a wrong one never costs an attempt to sign in
        await client.shows([CHECK_SHOW_ID])
        return await client.sign_in(email, password)
