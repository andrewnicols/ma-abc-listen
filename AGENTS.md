# AGENTS.md

This repository is a community provider for Music Assistant, an async Python server that plays
music from streaming services and libraries on the user's own speakers. It plays the podcasts,
programmes and stations a user saved in ABC Listen (Australia). It is meant for the community
catalog, but not submitted yet. The README says what it does and how to develop, test and release.

| Path | What it is |
|---|---|
| `abc_listen/client.py` | All requests to the ABC and their answers as `Show`, `Episode` and `Station` |
| `abc_listen/queries.py` | The GraphQL requests; imports nothing, as `scripts/check_api.py` loads it alone |
| `abc_listen/provider.py` | The provider: caching and the items of the server |
| `abc_listen/setup_flow.py` | Signing in |

The Home Assistant integration `ha-abc-listen` is a separate project with a client of its own.

## Never write code that

- gets around an account, a subscription tier, a region or a service's limit of streams, or gets
  around copy protection to give more than the service's own app gives the user's account
  (decoding protected audio with the user's own account to play it is fine);
- downloads, exports or archives music, or writes audio of a service to disk;
- hands a service's own audio address to anything outside the server (a media item, an API result
  or a route);
- calls a service's API without a throttler, asks again for what the cache holds, keeps sending
  while the service asks to wait, or walks its catalogue for one user action;
- sends the user's data anywhere but the service it connects to, loads code from somewhere else
  while it runs, or does something the manifest's description does not mention;
- offers AI assistants tools (`mcp_tools`) whose description or results do more than describe the
  tool and report what it did;
- replaces or wraps code of the server, or of a provider that ships with it, while it runs;
- uses internal code of the server, or of a provider that ships with it: a name that starts with
  an underscore, such as `mass.players._handle_cmd_stop`. Names the provider's own classes define
  or inherit, such as `self._attr_name`, are fine. A registry maintainer can allow it for one
  provider. When a public function is missing, ask for it in a
  [feature request](https://github.com/music-assistant/support/discussions/categories/feature-requests-and-ideas);
- mainly exists to load other providers, or third-party lists of sources;
- writes into the provider's own folder.

The [community catalog rules](https://github.com/music-assistant/.github/blob/main/COMMUNITY_CATALOG_RULES.md)
have the full text.

## Never commit

- The API key, tokens, cookies, account or user ids, network captures, real answers of an account,
  or decompiled app files. Test data is made up.
- ABC branding: the icon is original, and "unofficial" stays in the name.

## How the ABC works

- **Sign-in** (`login.abc.net.au`) is Gigya. `accounts.login` gives a session, `accounts.getJWT`
  turns it into a token for 15 minutes. An error is HTTP 200 with an `errorCode`: 403xxx means sign
  in again, except 403048, a rate limit. Never repeat a refused password: that can lock the account.
- **Favourites** (`api.seesaw.abc.net.au`) need that token and the id of the user, which is in the
  address. So no error or log holds an address.
- **Content** (`api.abc.net.au/terminus`) is GraphQL and needs `X-Api-Key`, which the user enters,
  but no login.
  - The id of a show is not the context id that finds its episodes, and one does not follow from
    the other: look the show up first (`primaryContext`).
  - Episodes come from a query the ABC stores for its iPhone app, as that takes any number of shows
    at once. If it goes away, `show_episodes_query` takes over.
  - Read image fields through `... on CoremediaImage`, or the answer is HTTP 422.
- **Stations** are HLS. The regional ones have ids of their own (`TRIPLEJ_PERTH`, `RN_WA`).

Look up shows and stations in batches, never one by one: a sync that sends a request per saved item
breaks the rules of the catalog. The arguments of a method with `@use_cache` are its key, so they
are text. After a change to a query, ask the maintainer to run `scripts/check_api.py`: the tests do
not reach the ABC.

## How to work here

- `uv run pytest`, `uv run ruff check .`, `uv run ruff format .`, `uv run mypy` and
  `uv run codespell` must pass.
- Never block the event loop; wrap blocking calls in `asyncio.to_thread`.
- Requirements in `manifest.json` are package names with version specifiers only, and come as
  wheels for the Python version and platform of the server: a package that only comes as source
  cannot be installed. A package that few others use, such as one of the maintainer's own, has an
  exact version (`my-package==1.2.3`) and is a single pure Python wheel.
- `min_server_version` in `manifest.json`, such as `"2.12"`, says that a version needs that server
  or a newer one; leave it out when the code works on every server the catalog checks.
- `provides` in `manifest.json` is for discovery only, such as the filters of the Marketplace;
  what the provider does always comes from its code. A music provider lists the media types it
  offers whatever its config or account (`artist`, `album`, `track`, `playlist`, `radio`,
  `podcast`, `audiobook`, `sound_effect`); a plugin lists its main features (`audio_source`, `ai`,
  `tts`, `scrobble`, `assistant`, `visualizer`, `recommendations`, `fun`).
- Follow the server's code style: Sphinx docstrings with `:param:`, the summary of a multi-line
  docstring on the line after the quotes, comments only where the code is not obvious.
- The server pin is the `music-assistant` line in `pyproject.toml`; change it only when asked,
  with `scripts/server_pin.py`.
- End the message of a commit that an AI assistant wrote or helped with by a line that says so, such
  as `Co-Authored-By: Claude <noreply@anthropic.com>`.

## Before the first release

1. Settle whether the ABC allows this use of its service and key.
2. Run `scripts/check_api.py`, and play an episode and a station on a server.
3. Publish the repository as `andrewnicols/ma-abc-listen`, let CI pass, and publish a release.
4. Submit it to the [community catalog](https://github.com/music-assistant/community-catalog).
