"""
Check that ABC still answers the requests of this provider.

It asks for the API key, or takes it from ABC_API_KEY. It needs no login and prints nothing
private. Run it from the root of the repository, with any Python 3.12 or newer:

    python3 scripts/check_api.py
"""

import getpass
import gzip
import json
import os
import runpy
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

QUERIES = runpy.run_path(str(Path(__file__).parents[1] / "abc_listen" / "queries.py"))
URL = "https://api.abc.net.au/terminus/graphql/query"
SHOWS = {"9333676": 9333672, "104788018": 104788022}
STATIONS = ["DOUBLEJ", "TRIPLEJ_PERTH", "LOCAL_PERTH", "RN", "RN_WA", "KIDSLISTEN_WA"]
HEADERS = {"Content-Type": "application/json", "User-Agent": "ma-abc-listen"}


def send(url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send a request and return its data."""
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(url, data=data, headers=HEADERS)  # noqa: S310 - https only
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
            answer = json.load(response)
    except urllib.error.HTTPError as err:
        raw = err.read()
        text = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        msg = f"HTTP {err.code} {text.decode(errors='replace')[:900]}"
        raise RuntimeError(msg) from None
    if answer.get("errors"):
        print("  note:", json.dumps(answer["errors"])[:600])
    if not answer.get("data"):
        msg = "no data"
        raise RuntimeError(msg)
    found: dict[str, Any] = answer["data"]
    return found


def batch(query: str, ids: list[str], **variables: int) -> dict[str, Any]:
    """Send a query for several ids and return the answers by id."""
    ids_by_name = {f"i{number}": item for number, item in enumerate(ids)}
    data = send(URL, {"query": QUERIES[query](len(ids)), "variables": {**ids_by_name, **variables}})
    return {item: data.get(f"r{number}") for number, item in enumerate(ids)}


def shows() -> str:
    """Look up several shows in one request."""
    found = batch("shows_query", list(SHOWS))
    contexts = {show: int(data["primaryContext"]["id"]) for show, data in found.items()}
    if contexts != SHOWS:
        msg = f"other contexts: {contexts}"
        raise RuntimeError(msg)
    return ", ".join(f"{data['title']!r}" for data in found.values())


def many_shows() -> str:
    """Look up as many shows as the provider asks for at once."""
    found = batch("shows_query", [str(number) for number in range(9333652, 9333702, 2)])
    return f"25 in one request, {sum(data is not None for data in found.values())} exist"


def stored_episodes() -> str:
    """Use the query ABC stores for its app."""
    extensions = {"persistedQuery": {"sha256Hash": QUERIES["EPISODES_HASH"], "version": 1}}
    variables = {"contextIds": list(SHOWS.values()), "limit": 10}
    query = {"extensions": json.dumps(extensions), "variables": json.dumps(variables)}
    data = send(f"{URL}?{urllib.parse.urlencode(query)}")
    return f"{len(data['coremediaSearch']['documents'])} episodes"


def listed_episodes() -> str:
    """Use the fallback for that query."""
    counts = []
    for show in batch("show_episodes_query", list(SHOWS), limit=5).values():
        documents = show["content"]["document"]
        documents = [documents] if isinstance(documents, dict) else documents
        items = [item for document in documents for item in document.get("items") or [] if item]
        episodes = [item.get("target") or item for item in items]
        counts.append(sum(bool(episode.get("renditions")) for episode in episodes))
    if not all(counts):
        msg = f"a show without episodes: {counts}"
        raise RuntimeError(msg)
    return f"{counts} episodes"


def stations() -> str:
    """Look up several stations in one request."""
    lines = []
    for station, data in batch("stations_query", STATIONS).items():
        urls = [
            stream["url"]
            for outlet in (data or {}).get("outlets") or []
            for stream in outlet.get("audioStreams") or []
        ]
        lines.append(f"\n        {station}: {(data or {}).get('title')} {urls[:1]}")
    return "".join(lines)


def main() -> int:
    """Run all checks and return the exit code."""
    key = os.environ.get("ABC_API_KEY") or getpass.getpass("API key (hidden): ")
    HEADERS["X-Api-Key"] = key.strip()
    failed = 0
    for check in (shows, many_shows, stored_episodes, listed_episodes, stations):
        try:
            print(f"OK    {check.__name__}: {check()}")
        except (RuntimeError, OSError, KeyError, TypeError, ValueError) as err:
            failed = 1
            print(f"FAIL  {check.__name__}: {type(err).__name__}: {err}")
    return failed


if __name__ == "__main__":
    sys.exit(main())
