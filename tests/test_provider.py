"""Tests of the provider, loaded by a real server. ABC is replaced and all data is made up."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any, Self

import pytest
from music_assistant_models.enums import FlowStepType, MediaType, ProviderTier, StreamType
from music_assistant_models.errors import LoginFailed, MediaNotFoundError
from music_assistant_models.media_items import PodcastEpisode

from music_assistant.models.music_provider import MusicProvider
from tests import DOMAIN

if TYPE_CHECKING:
    from collections.abc import Callable

    from music_assistant_models.setup_flow import SetupFlowStep

    from music_assistant.mass import MusicAssistant

FORM = {"username": " me@example.com ", "password": "pw", "api_key": " key ", "state": "wa"}


class Response:
    """An answer of ABC."""

    def __init__(self, data: Any, status: int = 200, headers: dict[str, str] | None = None) -> None:
        """Initialize the answer."""
        self.status = status
        self.headers = headers or {}
        self._data = data

    async def __aenter__(self) -> Self:
        """Enter the request."""
        return self

    async def __aexit__(self, *_args: object) -> None:
        """Leave the request."""

    async def json(self, content_type: str | None = None) -> Any:
        """Return the data."""
        return self._data


class Abc:
    """Stands in for ABC: its login, the favourites and the content."""

    def __init__(self) -> None:
        """Initialize the service."""
        self.saved = ["9333676", "200", "300"]
        self.gone: set[str] = set()
        self.login_error = self.session_error = 0
        self.key_works = self.has_stored_query = True
        self.rate_limits = 0
        self.token_refused = False
        self.requests: list[str] = []

    def request(self, method: str, url: str, **kwargs: Any) -> Response:
        """Answer a request."""
        kind = self._kind(method, url, kwargs)
        self.requests.append(kind)
        if self.rate_limits:
            self.rate_limits -= 1
            return Response(None, 429, {"Retry-After": "0"})
        answer: Callable[[dict[str, Any]], Response] = getattr(self, f"_{kind}")
        return answer(kwargs)

    @staticmethod
    def _kind(method: str, url: str, kwargs: dict[str, Any]) -> str:
        for part, kind in (
            ("accounts.login", "login"),
            ("accounts.getJWT", "token"),
            ("favourite_programs", "saved_shows"),
            ("favourite_stations", "saved_stations"),
        ):
            if part in url:
                return kind
        if method == "GET":
            return "stored_query"
        return str(kwargs["json"]["query"]).split("(")[0].removeprefix("query ").lower()

    def _login(self, kwargs: dict[str, Any]) -> Response:
        assert kwargs["data"]["loginID"] == "me@example.com"
        if self.login_error:
            return Response({"errorCode": self.login_error})
        return Response({"errorCode": 0, "UID": "UID", "sessionInfo": {"cookieValue": "SESSION"}})

    def _token(self, kwargs: dict[str, Any]) -> Response:
        assert kwargs["data"]["login_token"] == "SESSION"  # noqa: S105 - made up
        return Response({"errorCode": self.session_error, "id_token": "TOKEN"})

    def _saved_shows(self, kwargs: dict[str, Any]) -> Response:
        assert kwargs["headers"]["Authorization"] == "Bearer TOKEN"
        if self.token_refused:
            self.token_refused = False
            return Response(None, 401)
        return Response({"data": [{"key": key} for key in [*self.saved, "not a show"]]})

    def _saved_stations(self, _kwargs: dict[str, Any]) -> Response:
        return Response({"data": [{"key": "doublej"}, {"key": "local_perth"}, {"key": "rn"}]})

    def _shows(self, kwargs: dict[str, Any]) -> Response:
        return self._content(
            kwargs, lambda show: None if show in self.gone else {**_show(show), "id": show}
        )

    def _stations(self, kwargs: dict[str, Any]) -> Response:
        def station(service: str) -> dict[str, Any] | None:
            if service == "RN_WA":  # a region ABC does not know
                return None
            size = {"width": 340, "height": 340, "url": "https://img.example/station"}
            streams = [{"url": f"http://live.example/{service.lower()}.m3u8"}]
            return {
                "title": f"Station {service}",
                "primaryImage": {"sizes": [{"width": 9, "height": 5, "url": "x"}, size]},
                "outlets": [{"audioStreams": []}, {"audioStreams": streams}],
            }

        return self._content(kwargs, station)

    def _episodes(self, kwargs: dict[str, Any]) -> Response:
        def show(show_id: str) -> dict[str, Any]:
            items = [{"id": "teaser", "target": _episode(show_id, f"{show_id}1", 20)}, None, {}]
            return {"id": show_id, "content": {"document": {"items": items}}}

        return self._content(kwargs, show)

    def _stored_query(self, kwargs: dict[str, Any]) -> Response:
        if not self.has_stored_query:
            return Response({"errors": [{"message": "PersistedQueryNotFound"}]})
        contexts = json.loads(kwargs["params"]["variables"])["contextIds"]
        documents = [
            _episode(str(context + 4), f"{context}{number}", 20 + number)
            for context in contexts
            for number in (1, 2)
        ]
        silent = {**_episode("200", "silent", 30), "renditions": None}
        documents += [silent, _episode("999", "9990", 29)]  # 999 is not saved
        return Response({"data": {"coremediaSearch": {"documents": documents}}})

    def _content(self, kwargs: dict[str, Any], answer: Callable[[str], Any]) -> Response:
        if not self.key_works or kwargs["headers"]["X-Api-Key"] != "key":
            return Response(None, 403)
        variables = kwargs["json"]["variables"]
        ids = {key: value for key, value in variables.items() if key != "limit"}
        return Response({"data": {f"r{key[1:]}": answer(value) for key, value in ids.items()}})


def _image(name: str) -> dict[str, Any]:
    square = {"ratio": "1x1", "url": f"https://img.example/{name}"}
    return {"cropInfo": [{"key": "large", "value": [square]}]}


def _show(show_id: str) -> dict[str, Any]:
    return {
        "title": f"Show {show_id}",
        "primaryContext": {"id": str(int(show_id) - 4)},
        "thumbnailLink": _image(show_id),
        "description": {"plainText": " About the show "},
    }


def _episode(show_id: str, episode_id: str, day: int) -> dict[str, Any]:
    return {
        "id": episode_id,
        "title": f"Episode {episode_id}",
        "duration": 814,
        "publicationDate": f"2026-12-{day}T17:00:00+00:00",
        "caption": {"plainText": "About it"},
        "renditions": [
            {"url": f"https://audio.example/{episode_id}.mp3", "contentType": "audio/mpeg"}
        ],
        "program": {"id": show_id, "title": f"Show {show_id}", "thumbnailLink": _image(show_id)},
    }


@pytest.fixture
def abc(mass: MusicAssistant, monkeypatch: pytest.MonkeyPatch) -> Abc:
    """Replace ABC for the provider the server loaded."""
    service = Abc()

    class Session:
        """A session that only reaches the stand-in."""

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.request = service.request

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            """Leave the session."""

        async def close(self) -> None:
            """Close the session."""

    assert mass.get_provider_manifest(DOMAIN)
    __import__(f"music_assistant.providers.{DOMAIN}.setup_flow")
    for name in ("provider", "setup_flow"):
        module = sys.modules[f"music_assistant.providers.{DOMAIN}.{name}"]
        monkeypatch.setattr(module, "create_clientsession", Session)
    client = sys.modules[f"music_assistant.providers.{DOMAIN}.client"]
    manager = client.ThrottlerManager
    monkeypatch.setattr(
        client,
        "ThrottlerManager",
        lambda **kwargs: manager(**{**kwargs, "rate_limit": 1000, "initial_backoff": 0}),
    )
    return service


async def _submit(
    mass: MusicAssistant, step: SetupFlowStep, form: dict[str, Any] | None = None
) -> SetupFlowStep:
    return await mass.config.submit_setup_flow(step.flow_id, dict(form or FORM))


async def _add(mass: MusicAssistant) -> MusicProvider:
    step = await _submit(mass, await mass.config.setup_provider(DOMAIN))
    assert step.type == FlowStepType.FINISH, step
    assert step.result is not None
    provider = mass.get_provider(step.result["instance_id"])
    assert isinstance(provider, MusicProvider)
    return provider


async def test_provider_loads(mass: MusicAssistant) -> None:
    """The server loads the provider from this repository as a community provider."""
    assert mass.get_provider_manifest(DOMAIN).tier == ProviderTier.COMMUNITY


async def test_sign_in(mass: MusicAssistant, abc: Abc) -> None:
    """The setup tries the key before the password, and keeps the session but no password."""
    step = await mass.config.setup_provider(DOMAIN)
    abc.key_works = False
    step = await _submit(mass, step)
    assert step.errors
    assert "refused the API key" in str(step.errors["base"])
    assert "login" not in abc.requests
    abc.key_works = True
    abc.login_error = 403042
    step = await _submit(mass, step)
    assert step.errors
    assert "did not accept" in str(step.errors["base"])
    assert abc.requests.count("login") == 1
    assert '"pw"' not in json.dumps(step.to_dict())
    abc.login_error = 0
    step = await _submit(mass, step)
    assert step.type == FlowStepType.FINISH
    assert step.result is not None
    stored = mass.config.get(f"providers/{step.result['instance_id']}/setup_data")
    assert set(stored) == {"username", "api_key", "state", "uid", "login_token"}
    assert "SESSION" not in json.dumps(stored)  # encrypted


async def test_library(mass: MusicAssistant, abc: Abc) -> None:
    """The library has what is saved, for one request however much that is."""
    provider = await _add(mass)
    abc.requests.clear()
    shows = [show async for show in provider.get_library_podcasts()]
    assert [show.name for show in shows] == ["Show 9333676", "Show 200", "Show 300"]
    assert shows[0].metadata.description == "About the show"
    assert shows[0].metadata.images
    assert abc.requests.count("shows") == 1
    stations = [station async for station in provider.get_library_radios()]
    assert [station.name for station in stations] == [
        "Station DOUBLEJ",
        "Station LOCAL_PERTH",
        "Station RN",
    ]
    assert abc.requests.count("stations") == 1
    # a second look, or opening a saved show, is answered by the cache
    abc.requests.clear()
    assert (await provider.get_podcast("200")).name == "Show 200"
    assert (await provider.get_radio("rn")).name == "Station RN"
    assert len([show async for show in provider.get_library_podcasts()]) == 3
    assert abc.requests == []


async def test_many_shows_take_few_requests(mass: MusicAssistant, abc: Abc) -> None:
    """A large library is read in batches."""
    abc.saved = [str(number) for number in range(1000, 1060)]
    provider = await _add(mass)
    abc.requests.clear()
    assert len([show async for show in provider.get_library_podcasts()]) == 60
    assert abc.requests.count("shows") == 3


async def test_sync_keeps_a_show_without_details(mass: MusicAssistant, abc: Abc) -> None:
    """The sync drops a show that is not saved any more, but not one ABC cannot describe."""
    provider = await _add(mass)

    async def synced() -> list[str]:
        await provider._run_library_sync(MediaType.PODCAST)  # noqa: SLF001 - a test of the sync
        items = await mass.music.podcasts.library_items(provider=provider.instance_id)
        return sorted(item.name for item in items)

    assert await synced() == ["Show 200", "Show 300", "Show 9333676"]
    abc.saved, abc.gone = ["9333676", "200"], {"200"}
    # not the whole cache, as that also holds what the last sync found
    await mass.cache.clear(key_filter="_saved_shows")
    assert await synced() == ["Show 200", "Show 9333676"]


@pytest.mark.parametrize("stored_query", [True, False])
async def test_episodes(mass: MusicAssistant, abc: Abc, stored_query: bool) -> None:  # noqa: FBT001
    """A show has its episodes, also when ABC drops the stored query."""
    abc.has_stored_query = stored_query
    provider = await _add(mass)
    episodes = [episode async for episode in provider.get_podcast_episodes("200")]
    wanted = ["200|1962", "200|1961", "200|9990"] if stored_query else ["200|2001"]
    assert {episode.item_id for episode in episodes} == set(wanted)
    episode = next(item for item in episodes if item.item_id == wanted[0])
    assert episode.duration == 814
    assert episode.metadata.release_date
    assert episode.metadata.images
    assert (await provider.get_podcast_episode(wanted[0])).name == episode.name
    details = await provider.get_stream_details(wanted[0], MediaType.PODCAST_EPISODE)
    assert details.path == f"https://audio.example/{wanted[0].partition('|')[2]}.mp3"
    assert details.stream_type == StreamType.HTTP
    assert details.allow_seek
    assert "audio.example" not in json.dumps(episode.to_dict())
    for unknown in ("200|7", "x|1", "", "200"):
        with pytest.raises(MediaNotFoundError):
            await provider.get_stream_details(unknown, MediaType.PODCAST_EPISODE)


@pytest.mark.usefixtures("abc")
async def test_stations_follow_the_state(mass: MusicAssistant) -> None:
    """A station plays its regional stream, and its own where the region has none."""
    provider = await _add(mass)
    streams = {}
    for station in ("doublej", "local_perth", "rn"):
        details = await provider.get_stream_details(station, MediaType.RADIO)
        assert details.stream_type == StreamType.HLS
        streams[station] = details.path
    assert streams == {
        "doublej": "https://live.example/doublej_perth.m3u8",
        "local_perth": "https://live.example/local_perth.m3u8",
        "rn": "https://live.example/rn.m3u8",
    }
    with pytest.raises(MediaNotFoundError):
        await provider.get_radio("no such station")


async def test_browse_latest(mass: MusicAssistant, abc: Abc) -> None:
    """The newest episodes of all saved shows are in one folder, and can be played from it."""
    provider = await _add(mass)
    root = await provider.browse(f"{provider.instance_id}://")
    assert root[0].item_id == "latest"
    abc.requests.clear()
    latest = await provider.browse(f"{provider.instance_id}://latest")
    assert abc.requests.count("stored_query") == 1
    assert len(latest) == 6
    dates = [item.metadata.release_date for item in latest if isinstance(item, PodcastEpisode)]
    assert dates == sorted(dates, key=str, reverse=True)
    assert await provider.get_stream_details(latest[0].item_id, MediaType.PODCAST_EPISODE)


async def test_waits_when_asked(mass: MusicAssistant, abc: Abc) -> None:
    """A rate limit is waited out, and a refused token replaced once."""
    provider = await _add(mass)
    abc.rate_limits = 1
    await mass.cache.clear()
    assert len([show async for show in provider.get_library_podcasts()]) == 3
    abc.token_refused = True
    abc.requests.clear()
    await mass.cache.clear()
    assert len([show async for show in provider.get_library_podcasts()]) == 3
    assert abc.requests.count("token") == 1


async def test_ended_session(mass: MusicAssistant, abc: Abc) -> None:
    """An ended session asks the user to sign in again."""
    provider = await _add(mass)
    abc.session_error, abc.token_refused = 403005, True
    await mass.cache.clear()
    with pytest.raises(LoginFailed):
        await provider.browse(f"{provider.instance_id}://latest")
