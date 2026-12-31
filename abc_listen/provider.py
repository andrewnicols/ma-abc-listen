"""The podcasts, programmes and stations a user saved in ABC Listen."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

import aiohttp
from music_assistant_models.enums import (
    ContentType,
    ImageType,
    MediaType,
    ProviderFeature,
    StreamType,
)
from music_assistant_models.errors import (
    LoginFailed,
    MediaNotFoundError,
    UnplayableMediaError,
)
from music_assistant_models.media_items import (
    AudioFormat,
    BrowseFolder,
    ItemMapping,
    MediaItemImage,
    MediaItemMetadata,
    Podcast,
    PodcastEpisode,
    ProviderMapping,
    Radio,
    UniqueList,
)
from music_assistant_models.streamdetails import StreamDetails

from music_assistant.controllers.cache import use_cache
from music_assistant.helpers.aiohttp_client import create_clientsession
from music_assistant.helpers.datetime import from_iso_string
from music_assistant.helpers.podcast_parsers import rank_episodes_by_date
from music_assistant.models.music_provider import MusicProvider

from .client import SHOW_ID, STATION_ID, AbcClient, Episode, Show, Station
from .constants import CONF_API_KEY, CONF_LOGIN_TOKEN, CONF_STATE, CONF_UID

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Iterator, Sequence
    from datetime import datetime

    from music_assistant_models.media_items import MediaItemType

SUPPORTED_FEATURES = {
    ProviderFeature.BROWSE,
    ProviderFeature.LIBRARY_PODCASTS,
    ProviderFeature.LIBRARY_RADIOS,
}
BROWSE_LATEST = "latest"

SAVED_CACHE = 60
EPISODES_CACHE = 15 * 60
STATIONS_CACHE = 60 * 60
SHOWS_CACHE = 24 * 60 * 60


class AbcListenProvider(MusicProvider):
    """A music source with what the user saved in ABC Listen. It never changes the account."""

    _session: aiohttp.ClientSession | None = None
    _client: AbcClient

    @property
    def max_concurrent_streams(self) -> None:
        """Return no limit: the streams are public and need no account."""
        return

    async def handle_async_init(self) -> None:
        """Check the stored session, so that an ended one asks the user to sign in again."""
        self._session = create_clientsession(self.mass, cookie_jar=aiohttp.DummyCookieJar())
        self._client = AbcClient(
            self._session,
            self.logger,
            api_key=str(self.get_setup_value(CONF_API_KEY)),
            uid=str(self.get_setup_value(CONF_UID)),
            login_token=str(self.get_setup_value(CONF_LOGIN_TOKEN)),
        )
        try:
            await self._client.saved_show_ids()
        except BaseException:
            await self._session.close()
            raise

    async def unload(self, is_removed: bool = False) -> None:  # noqa: FBT001, FBT002
        """
        Close the connection to ABC.

        :param is_removed: Whether the provider is removed, not only stopped.
        """
        if self._session:
            await self._session.close()

    async def get_library_podcasts(self) -> AsyncGenerator[Podcast]:
        """Return the saved podcasts and programmes."""
        saved = await self._saved_shows()
        shows = {show.id: show for show in await self._shows(",".join(saved))}
        for show_id in saved:
            if show := shows.get(show_id):
                yield self._podcast(show)
            else:
                self._report_missing(MediaType.PODCAST, show_id)

    async def get_library_radios(self) -> AsyncGenerator[Radio]:
        """Return the saved stations."""
        saved = await self._saved_stations()
        stations = {
            station.id: station for station in await self._stations(",".join(saved), self._state)
        }
        for station_id in saved:
            if station := stations.get(station_id):
                yield self._radio(station)
            else:
                self._report_missing(MediaType.RADIO, station_id)

    async def get_podcast(self, prov_podcast_id: str) -> Podcast:
        """
        Return a podcast or programme.

        :param prov_podcast_id: The id of the show.
        """
        return self._podcast(await self._show(prov_podcast_id))

    async def get_podcast_episodes(self, prov_podcast_id: str) -> AsyncGenerator[PodcastEpisode]:
        """
        Return the newest episodes of a podcast or programme.

        :param prov_podcast_id: The id of the show.
        """
        show = await self._show(prov_podcast_id)
        episodes = await self._episodes(show.id)
        positions = rank_episodes_by_date([_published(episode) for episode in episodes])
        for episode, position in zip(episodes, positions, strict=True):
            yield self._podcast_episode(show.id, show.title, episode, position)

    async def get_podcast_episode(self, prov_episode_id: str) -> PodcastEpisode:
        """
        Return an episode.

        :param prov_episode_id: The id of the show and that of the episode.
        """
        async for episode in self.get_podcast_episodes(prov_episode_id.partition("|")[0]):
            if episode.item_id == prov_episode_id:
                return episode
        msg = f"Episode {prov_episode_id} is not listed any more"
        raise MediaNotFoundError(msg)

    async def get_radio(self, prov_radio_id: str) -> Radio:
        """
        Return a station.

        :param prov_radio_id: The id of the station.
        """
        return self._radio(await self._station(prov_radio_id))

    async def get_stream_details(self, item_id: str, media_type: MediaType) -> StreamDetails:
        """
        Return where the audio of an episode or station is.

        :param item_id: The id of the item.
        :param media_type: The type of the item.
        """
        if media_type == MediaType.RADIO:
            return self._station_stream(await self._station(item_id))
        if media_type != MediaType.PODCAST_EPISODE:
            msg = f"Unsupported media type: {media_type}"
            raise UnplayableMediaError(msg)
        show_id, _, episode_id = item_id.partition("|")
        show = await self._show(show_id)
        for episode in await self._episodes(show.id):
            if episode.id == episode_id:
                return StreamDetails(
                    provider=self.instance_id,
                    item_id=item_id,
                    audio_format=AudioFormat(content_type=ContentType.try_parse(episode.mime_type)),
                    media_type=media_type,
                    stream_type=StreamType.HTTP,
                    path=episode.url,
                    duration=episode.duration or None,
                    can_seek=True,
                    allow_seek=True,
                )
        msg = f"Episode {item_id} is not listed any more"
        raise MediaNotFoundError(msg)

    async def browse(self, path: str) -> Sequence[MediaItemType | ItemMapping | BrowseFolder]:
        """
        Browse the saved shows and stations, and the newest episodes of all shows.

        :param path: The path to browse.
        """
        subpath = path.partition("://")[2]
        if subpath == BROWSE_LATEST:
            saved = await self._saved_shows()
            return [
                self._podcast_episode(episode.show_id, episode.show_title, episode)
                for episode in await self._latest_episodes(",".join(saved))
                # it is played by way of its show, so that has to be one we know
                if episode.show_id in saved
            ]
        items = await super().browse(path)
        if subpath:
            return items
        latest = BrowseFolder(
            item_id=BROWSE_LATEST,
            provider=self.instance_id,
            path=f"{self.instance_id}://{BROWSE_LATEST}",
            name="Latest episodes",
        )
        return [latest, *items]

    @property
    def _state(self) -> str:
        """Return the state that picks the regional streams."""
        return str(self.get_setup_value(CONF_STATE))

    @contextmanager
    def _sign_in_again(self) -> Iterator[None]:
        """Stop the provider and ask the user to sign in when ABC ended the session."""
        try:
            yield
        except LoginFailed as err:
            self.unload_with_error(err)
            raise

    # The arguments of the methods below are text, as they are the key in the cache.

    @use_cache(SAVED_CACHE)
    async def _saved_shows(self) -> list[str]:
        """Return the ids of the saved shows."""
        with self._sign_in_again():
            return await self._client.saved_show_ids()

    @use_cache(SAVED_CACHE)
    async def _saved_stations(self) -> list[str]:
        """Return the ids of the saved stations."""
        with self._sign_in_again():
            return await self._client.saved_station_ids()

    @use_cache(SHOWS_CACHE, allow_expired_cache=True)
    async def _shows(self, show_ids: str) -> list[Show]:
        """Return shows by their ids, separated by commas."""
        with self._sign_in_again():
            return await self._client.shows(show_ids.split(",")) if show_ids else []

    @use_cache(STATIONS_CACHE)
    async def _stations(self, station_ids: str, state: str) -> list[Station]:
        """Return stations by their ids, separated by commas."""
        with self._sign_in_again():
            return await self._client.stations(station_ids.split(","), state) if station_ids else []

    @use_cache(EPISODES_CACHE)
    async def _episodes(self, show_id: str) -> list[Episode]:
        """Return the newest episodes of one show."""
        show = await self._show(show_id)
        with self._sign_in_again():
            return await self._client.episodes([show])

    @use_cache(EPISODES_CACHE)
    async def _latest_episodes(self, show_ids: str) -> list[Episode]:
        """Return the newest episodes of several shows, their ids separated by commas."""
        shows = await self._shows(show_ids)
        with self._sign_in_again():
            return await self._client.episodes(shows)

    async def _show(self, show_id: str) -> Show:
        """Return one show, or raise when there is none."""
        if SHOW_ID.fullmatch(show_id):
            # a saved show comes with all others, which are mostly in the cache already
            saved = await self._saved_shows()
            for show in await self._shows(",".join(saved) if show_id in saved else show_id):
                if show.id == show_id:
                    return show
        msg = f"Show {show_id} not found"
        raise MediaNotFoundError(msg)

    async def _station(self, station_id: str) -> Station:
        """Return one station, or raise when there is none."""
        if STATION_ID.fullmatch(station_id):
            saved = await self._saved_stations()
            ids = ",".join(saved) if station_id in saved else station_id
            for station in await self._stations(ids, self._state):
                if station.id == station_id:
                    return station
        msg = f"Station {station_id} not found"
        raise MediaNotFoundError(msg)

    def _report_missing(self, media_type: MediaType, item_id: str) -> None:
        """Keep a saved item in the library that ABC does not describe at the moment."""
        msg = f"ABC has no details of {item_id}"
        self.report_skipped_sync_item(media_type, item_id, MediaNotFoundError(msg))

    def _station_stream(self, station: Station) -> StreamDetails:
        """Return where the audio of a station is."""
        is_hls = station.url.partition("?")[0].lower().endswith(".m3u8")
        return StreamDetails(
            provider=self.instance_id,
            item_id=station.id,
            audio_format=AudioFormat(
                content_type=ContentType.AAC if is_hls else ContentType.UNKNOWN
            ),
            media_type=MediaType.RADIO,
            stream_type=StreamType.HLS if is_hls else StreamType.HTTP,
            path=station.url,
            can_seek=False,
            allow_seek=False,
        )

    def _podcast(self, show: Show) -> Podcast:
        """Return a show as an item of the server."""
        return Podcast(
            item_id=show.id,
            provider=self.instance_id,
            name=show.title,
            publisher="ABC",
            provider_mappings=self._mapping(show.id),
            metadata=self._metadata(show.description, show.image),
        )

    def _podcast_episode(
        self, show_id: str, show_title: str, episode: Episode, position: int = 0
    ) -> PodcastEpisode:
        """Return an episode as an item of the server, with an id that also names its show."""
        item_id = f"{show_id}|{episode.id}"
        item = PodcastEpisode(
            item_id=item_id,
            provider=self.instance_id,
            name=episode.title,
            position=position,
            duration=episode.duration,
            podcast=ItemMapping(
                media_type=MediaType.PODCAST,
                item_id=show_id,
                provider=self.instance_id,
                name=show_title,
            ),
            provider_mappings=self._mapping(item_id),
            metadata=self._metadata(episode.description, episode.image),
        )
        item.metadata.release_date = _published(episode)
        return item

    def _radio(self, station: Station) -> Radio:
        """Return a station as an item of the server."""
        return Radio(
            item_id=station.id,
            provider=self.instance_id,
            name=station.title,
            provider_mappings=self._mapping(station.id),
            metadata=self._metadata("", station.image),
        )

    def _mapping(self, item_id: str) -> set[ProviderMapping]:
        """Return what links an item to this provider."""
        return {
            ProviderMapping(
                item_id=item_id,
                provider_domain=self.domain,
                provider_instance=self.instance_id,
            )
        }

    def _metadata(self, description: str, image: str | None) -> MediaItemMetadata:
        """Return the description and artwork of an item."""
        metadata = MediaItemMetadata(description=description or None)
        if image:
            metadata.images = UniqueList(
                [
                    MediaItemImage(
                        type=ImageType.THUMB,
                        path=image,
                        provider=self.instance_id,
                        remotely_accessible=True,
                    )
                ]
            )
        return metadata


def _published(episode: Episode) -> datetime | None:
    """Return when an episode was published."""
    return from_iso_string(episode.published) if episode.published else None
