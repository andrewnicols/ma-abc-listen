"""The GraphQL requests to ABC. Imports nothing, so scripts/check_api.py can load it alone."""

# The newest episodes of any number of shows in one request: a query that ABC stores for its
# iPhone app (version 9.41.0). Its answer is a `coremediaSearch` with `documents`.
EPISODES_HASH = "8b76cd919528cacec8f820d4ba5348e23948d67bff4d89a1afd1a93b04f2cb1d"

# an image has its addresses only as a CoremediaImage: without that ABC answers HTTP 422
_IMAGE = "thumbnailLink { ... on CoremediaImage { id cropInfo { key value { ratio url } } } }"
_SHOW = f"id title description {{ plainText }} primaryContext {{ id }} {_IMAGE}"
_EPISODE = (
    "id title duration publicationDate caption { plainText } renditions { contentType url } "
    f"{_IMAGE} program {{ id title {_IMAGE} }}"
)
_EPISODES = (
    'id title content: contextSettings { document(name: "program.content.collection") { '
    "... on CoremediaCollection { id items(limit: $limit) { "
    f"... on CoremediaAudio {{ {_EPISODE} }} "
    f"... on CoremediaTeaser {{ id target {{ ... on CoremediaAudio {{ {_EPISODE} }} }} }} "
    "} } } }"
)
_STATION = "id title primaryImage { sizes { width height url } } outlets { audioStreams { url } }"


def shows_query(count: int) -> str:
    """
    Return a query for several shows, with the variables i0, i1 and so on.

    :param count: The number of shows. Their answers are named r0, r1 and so on.
    """
    return _query("Shows", "ID!", "CoremediaProgram(id: ", _SHOW, count)


def show_episodes_query(count: int) -> str:
    """
    Return a query for the episodes of several shows, for when the stored query is gone.

    :param count: The number of shows. It also takes the variable `limit`, per show.
    """
    return _query("Episodes", "ID!", "CoremediaProgram(id: ", _EPISODES, count, "$limit: Int, ")


def stations_query(count: int) -> str:
    """
    Return a query for several stations.

    :param count: The number of stations.
    """
    return _query("Stations", "PapiServiceID!", "PapiService(service: ", _STATION, count)


def _query(  # noqa: PLR0913, PLR0917 - one place that puts the queries together
    name: str, id_type: str, call: str, fields: str, count: int, variables: str = ""
) -> str:
    """Return a query that asks for the same fields of several ids at once."""
    ids = ", ".join(f"$i{number}: {id_type}" for number in range(count))
    parts = " ".join(f"r{number}: {call}$i{number}) {{ ...F }}" for number in range(count))
    fragment = call.partition("(")[0]
    return f"query {name}({variables}{ids}) {{ {parts} }} fragment F on {fragment} {{ {fields} }}"
