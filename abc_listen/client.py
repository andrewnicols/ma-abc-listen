"""Client for the ABC account and the content of ABC Listen."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from itertools import batched
from typing import TYPE_CHECKING, Any

import aiohttp
from mashumaro import DataClassDictMixin
from music_assistant_models.errors import (
    InvalidDataError,
    LoginFailed,
    RateLimited,
    ResourceTemporarilyUnavailable,
)

from music_assistant.helpers.throttle_retry import (
    ThrottlerManager,
    parse_retry_after,
    throttle_with_retries,
)

from .constants import CITY_STATIONS, STATE_STATIONS, STATES
from .queries import EPISODES_HASH, show_episodes_query, shows_query, stations_query

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable, Sequence

LOGIN_URL = "https://login.abc.net.au/"
SAVED_URL = "https://api.seesaw.abc.net.au/v3/saved/"
CONTENT_URL = "https://api.abc.net.au/terminus/graphql/query"
# names ABC's sign-in site to its login service (Gigya); every visitor sends it
LOGIN_SITE_KEY = "3_IOO-9cJoOAtokw4zcxO55h3m5nHnCiE2pbQLkD3lMZRpQRxfCMErINbcxyKrXcjj"
LOGIN_RATE_LIMITED = 403048

TIMEOUT = aiohttp.ClientTimeout(total=20)
TOKEN_SECONDS = 900
# shows or stations asked for in one request
BATCH_SIZE = 25
EPISODE_LIMIT = 100
# per show, when the episodes of all shows have to come from their own lists
FALLBACK_EPISODE_LIMIT = 10

SHOW_ID = re.compile(r"[0-9]+")
STATION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class ApiKeyRefused(LoginFailed):
    """ABC does not accept the API key."""


class _QueryGone(Exception):
    """ABC no longer has a stored query."""


@dataclass(slots=True)
class Show(DataClassDictMixin):
    """A podcast or programme."""

    id: str
    title: str
    description: str = ""
    image: str | None = None
    # what ABC finds the episodes by; it cannot be derived from the id
    context_id: int | None = None


@dataclass(slots=True)
class Episode(DataClassDictMixin):
    """An episode with audio."""

    id: str
    title: str
    show_id: str
    show_title: str
    url: str
    mime_type: str
    published: str = ""
    duration: int = 0
    description: str = ""
    image: str | None = None


@dataclass(slots=True)
class Station(DataClassDictMixin):
    """A live station."""

    id: str
    title: str
    url: str
    image: str | None = None


@dataclass(slots=True)
class _Token:
    """A short-lived token for the favourites."""

    value: str = ""
    until: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class AbcClient:
    """
    Read what a user saved in ABC Listen. Nothing is ever changed at ABC.

    Every request goes through the throttler of the server. Messages of errors hold no address,
    as those contain the id of the user.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        logger: logging.Logger,
        api_key: str,
        uid: str = "",
        login_token: str = "",
    ) -> None:
        """
        Initialize the client.

        :param session: The session for the requests, without a cookie jar.
        :param logger: The logger of the provider.
        :param api_key: The key ABC Listen sends for shows and stations.
        :param uid: The id of the user, once signed in.
        :param login_token: The session of the user, once signed in.
        """
        self.logger = logger
        # ABC documents no limit
        self.throttler = ThrottlerManager(rate_limit=2, period=1, retry_attempts=3)
        self._session = session
        self._api_key = api_key
        self._uid = uid
        self._login_token = login_token
        self._token = _Token()

    async def sign_in(self, email: str, password: str) -> tuple[str, str]:
        """
        Return the user id and session for an email address and password.

        :param email: The email address of the account.
        :param password: Its password, which is not kept.
        :raises LoginFailed: When ABC does not accept them.
        """
        data = await self._login("accounts.login", loginID=email, password=password)
        login_token = (data.get("sessionInfo") or {}).get("cookieValue")
        if not data.get("UID") or not login_token:
            msg = "ABC did not return a session"
            raise InvalidDataError(msg)
        return str(data["UID"]), str(login_token)

    async def saved_show_ids(self) -> list[str]:
        """Return the ids of the saved podcasts and programmes, in the order of the app."""
        return await self._saved("favourite_programs/program", SHOW_ID)

    async def saved_station_ids(self) -> list[str]:
        """Return the ids of the saved stations, in the order of the app."""
        return await self._saved("favourite_stations/station", STATION_ID)

    async def shows(self, show_ids: Sequence[str]) -> list[Show]:
        """
        Return shows. One that ABC does not have any more is left out.

        :param show_ids: The ids of the shows.
        """
        found = await self._batches(shows_query, show_ids)
        return [_show(show_id, data) for show_id, data in found.items()]

    async def stations(self, station_ids: Sequence[str], state: str) -> list[Station]:
        """
        Return stations with the stream for a state. One without a stream is left out.

        :param station_ids: The ids of the stations.
        :param state: The state of the user, a key of STATES.
        """
        regional = {station_id: regional_id(station_id, state) for station_id in station_ids}
        # the name and image come from the station itself, as those of a region can be missing
        services = dict.fromkeys(
            service for name, region in regional.items() for service in (name.upper(), region)
        )
        found = await self._batches(stations_query, list(services))
        result = []
        for station_id, region in regional.items():
            data = found.get(station_id.upper()) or {}
            if url := _stream(found.get(region) or {}) or _stream(data):
                result.append(
                    Station(
                        id=station_id,
                        title=data.get("title") or station_id.replace("_", " ").title(),
                        url=url,
                        image=_station_image(data),
                    )
                )
        return result

    async def episodes(self, shows: Sequence[Show]) -> list[Episode]:
        """
        Return the newest episodes of shows together, the newest first.

        :param shows: The shows.
        """
        contexts = [show.context_id for show in shows if show.context_id is not None]
        if not contexts:
            return []
        try:
            data = await self._stored_query(
                EPISODES_HASH, {"contextIds": contexts, "limit": EPISODE_LIMIT}
            )
            documents = (data.get("coremediaSearch") or {}).get("documents") or []
        except _QueryGone:
            self.logger.debug("ABC dropped its query for episodes, using the lists of the shows")
            limit = EPISODE_LIMIT if len(shows) == 1 else FALLBACK_EPISODE_LIMIT
            found = await self._batches(
                show_episodes_query, [show.id for show in shows], limit=limit
            )
            documents = [item for show in found.values() for item in _listed(show)]
        # an episode can be in the lists of two shows
        episodes = {
            episode.id: episode
            for document in documents
            if (episode := _episode(document)) is not None
        }
        newest = sorted(episodes.values(), key=lambda episode: episode.published, reverse=True)
        return newest[:EPISODE_LIMIT]

    async def _saved(self, path: str, id_format: re.Pattern[str]) -> list[str]:
        """Return the ids of one kind of favourite."""
        for _ in range(2):
            token = await self._bearer()
            status, data = await self._request(
                "GET",
                f"{SAVED_URL}{path}",
                params={"UID": self._uid, "source": "listen", "orderBy": "order,asc"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if status in (401, 403):
                # the token ended early: get a new one, once
                self._token.until = 0.0
                continue
            items = data.get("data") if isinstance(data, dict) else None
            if status != 200 or not isinstance(items, list):
                msg = f"ABC gave no favourites (HTTP {status})"
                raise InvalidDataError(msg)
            ids = (str(item.get("key")) for item in items if isinstance(item, dict))
            return list(dict.fromkeys(key for key in ids if id_format.fullmatch(key)))
        msg = "ABC no longer accepts this sign-in"
        raise LoginFailed(msg)

    async def _bearer(self) -> str:
        """Return a token for the favourites, a new one when the last is about to end."""
        async with self._token.lock:
            if time.monotonic() >= self._token.until:
                data = await self._login(
                    "accounts.getJWT", login_token=self._login_token, expiration=TOKEN_SECONDS
                )
                if not data.get("id_token"):
                    msg = "ABC did not return a token"
                    raise InvalidDataError(msg)
                self._token.value = str(data["id_token"])
                self._token.until = time.monotonic() + TOKEN_SECONDS - 60
            return self._token.value

    async def _login(self, method: str, **fields: str | int) -> dict[str, Any]:
        """Call ABC's login service, which reports an error with HTTP status 200."""
        status, data = await self._request(
            "POST",
            f"{LOGIN_URL}{method}",
            data={"apiKey": LOGIN_SITE_KEY, "format": "json", **fields},
        )
        if status != 200 or not isinstance(data, dict):
            msg = f"ABC's login service answered HTTP {status}"
            raise InvalidDataError(msg)
        code = int(data.get("errorCode") or 0)
        if not code:
            return data
        msg = f"ABC's login service answered error {code}"
        if code // 1000 == 403 and code != LOGIN_RATE_LIMITED:
            raise LoginFailed(msg)
        raise InvalidDataError(msg)

    async def _batches(
        self, query: Callable[[int], str], ids: Sequence[str], **variables: int
    ) -> dict[str, dict[str, Any]]:
        """Return what ABC has for each id, asking for many ids in one request."""
        result: dict[str, dict[str, Any]] = {}
        for batch in batched(ids, BATCH_SIZE, strict=False):
            body = {
                "query": query(len(batch)),
                "variables": {**{f"i{n}": item for n, item in enumerate(batch)}, **variables},
            }
            status, data = await self._content("POST", json=body)
            if status != 200 or data is None:
                msg = f"ABC did not accept a request (HTTP {status})"
                raise InvalidDataError(msg)
            for number, item in enumerate(batch):
                if isinstance(found := data.get(f"r{number}"), dict):
                    result[item] = found
        return result

    async def _stored_query(self, query_hash: str, variables: dict[str, Any]) -> dict[str, Any]:
        """Return the answer to a query that ABC stores."""
        extensions = {"persistedQuery": {"sha256Hash": query_hash, "version": 1}}
        status, data = await self._content(
            "GET",
            params={
                "extensions": json.dumps(extensions, separators=(",", ":")),
                "variables": json.dumps(variables, separators=(",", ":")),
            },
        )
        if data is None:
            msg = f"HTTP {status}"
            raise _QueryGone(msg)
        return data

    async def _content(self, method: str, **kwargs: Any) -> tuple[int, dict[str, Any] | None]:
        """Send a GraphQL request and return the status and the data, None without any."""
        headers = {"X-Api-Key": self._api_key, "Content-Type": "application/json"}
        status, body = await self._request(method, CONTENT_URL, headers=headers, **kwargs)
        if status in (401, 403):
            msg = "ABC refused the API key"
            raise ApiKeyRefused(msg)
        data = body.get("data") if isinstance(body, dict) else None
        return status, data if isinstance(data, dict) else None

    @throttle_with_retries
    async def _request(self, /, method: str, url: str, **kwargs: Any) -> tuple[int, Any]:
        """Send one request and return the status and the JSON, None when there is no answer."""
        try:
            async with self._session.request(method, url, timeout=TIMEOUT, **kwargs) as response:
                if response.status == 429:
                    msg = "ABC asks to wait"
                    raise RateLimited(
                        msg, backoff_time=parse_retry_after(response.headers.get("Retry-After"))
                    )
                if response.status >= 500:
                    msg = f"ABC answered HTTP {response.status}"
                    raise ResourceTemporarilyUnavailable(
                        msg, backoff_time=parse_retry_after(response.headers.get("Retry-After"))
                    )
                if response.status != 200:
                    return response.status, None
                return 200, await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            msg = f"Could not reach ABC ({type(err).__name__})"
            raise ResourceTemporarilyUnavailable(msg) from None
        except ValueError:
            return 200, None


def regional_id(station_id: str, state: str) -> str:
    """
    Return ABC's id of a station in a state.

    :param station_id: The id of the station, as saved by the user.
    :param state: A key of STATES.
    """
    service = station_id.upper()
    if region := STATES.get(state):
        city, name = region
        if service in CITY_STATIONS:
            return f"{service}_{city}"
        if service in STATE_STATIONS:
            return f"{service}_{name}"
    return service


def _show(show_id: str, data: dict[str, Any]) -> Show:
    """Return a show from ABC's data."""
    context = str((data.get("primaryContext") or {}).get("id") or "")
    return Show(
        id=show_id,
        title=data.get("title") or f"Show {show_id}",
        description=_text(data.get("description")),
        image=_image(data),
        context_id=int(context) if context.isdecimal() else None,
    )


def _episode(data: dict[str, Any]) -> Episode | None:
    """Return an episode from ABC's data, None without audio or a show."""
    show = data.get("program") or {}
    audio = next(
        (
            rendition
            for rendition in data.get("renditions") or []
            if str(rendition.get("contentType")).startswith("audio/")
            and str(rendition.get("url")).startswith("https://")
        ),
        None,
    )
    if audio is None or not data.get("id") or not show.get("id"):
        return None
    return Episode(
        id=str(data["id"]),
        title=data.get("title") or "Untitled",
        show_id=str(show["id"]),
        show_title=show.get("title") or "",
        url=audio["url"],
        mime_type=audio["contentType"],
        published=data.get("publicationDate") or "",
        duration=int(data.get("duration") or 0),
        description=_text(data.get("caption")),
        image=_image(data) or _image(show),
    )


def _listed(show: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the episodes in the list of a show, some of which are behind a teaser."""
    documents = (show.get("content") or {}).get("document") or []
    if isinstance(documents, dict):
        documents = [documents]
    items = [item for document in documents for item in (document or {}).get("items") or []]
    return [item.get("target") or item for item in items if item]


def _stream(station: dict[str, Any]) -> str | None:
    """Return the first stream of a station, the one ABC's app plays."""
    urls = (
        str(stream["url"]).replace("http://", "https://", 1)
        for outlet in station.get("outlets") or []
        for stream in (outlet or {}).get("audioStreams") or []
        if stream and stream.get("url")
    )
    return next((url for url in urls if url.startswith("https://")), None)


def _station_image(station: dict[str, Any]) -> str | None:
    """Return the largest square image of a station."""
    sizes = (station.get("primaryImage") or {}).get("sizes") or []
    square = [size for size in sizes if size.get("url") and size["width"] == size["height"]]
    best = max(square, key=lambda size: int(size["width"] or 0), default=None)
    return str(best["url"]) if best else None


def _image(item: dict[str, Any]) -> str | None:
    """Return the large square image of a show or episode."""
    for crop in (item.get("thumbnailLink") or {}).get("cropInfo") or []:
        if crop.get("key") == "large":
            for value in crop.get("value") or []:
                if value.get("ratio") == "1x1" and value.get("url"):
                    return str(value["url"])
    return None


def _text(value: dict[str, Any] | None) -> str:
    """Return the plain text of a text with markup."""
    return str((value or {}).get("plainText") or "").strip()
