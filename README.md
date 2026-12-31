# ABC Listen for Music Assistant (unofficial)

Play the podcasts, programmes and live stations saved in your
[ABC Listen](https://www.abc.net.au/listen) (Australia) account on the speakers of your
[Music Assistant](https://music-assistant.io) server.

This project is not affiliated with or endorsed by the ABC. It uses the same private service as
the ABC Listen app, which the ABC can change at any time and has not opened to others. Whether you
use it with your account is your own decision.

> **Status:** in development, and not in the community catalog of Music Assistant yet. Until then,
> run it with the development server below.

## What it does

- Your saved podcasts and programmes appear in the library, with artwork, descriptions and up to
  100 of the newest episodes each.
- Your saved stations appear as radio. triple j, Double J, Classic, Radio National and Kids listen
  play the stream of your state.
- **Browse** has a folder with the newest episodes of all your saved shows.

It only reads: nothing changes in your ABC account. Save or remove shows in the ABC Listen app, and
the library follows at its next sync. It does not search the ABC, show the current song of a
station, or share how far you listened with the app.

## Set it up

Once it is in the catalog:

1. In Music Assistant, enable the community catalog in the Marketplace and install
   **ABC Listen (unofficial)**.
2. Add it under **Settings > Music sources**, with:
   - the email and password of your ABC account. The password is used once and not stored; the
     session it gives is stored encrypted. An account that only uses emailed codes, Apple or
     Facebook needs a password first;
   - the [API key](#the-api-key);
   - your state.

When the ABC ends your session, Music Assistant asks you to sign in again.

### The API key

The ABC Listen app sends a key, `X-Api-Key`, when it asks for shows and stations. It is not part of
this project. It is the same for everyone and not tied to your account. To find it, either:

- open the ABC Listen app for Android in a decompiler such as
  [jadx](https://github.com/skylot/jadx) and search for `X-Api-Key`; or
- look at the requests of the app on your own device to `api.abc.net.au`.

Please do not post it in an issue. When the ABC changes it, enter the new one by signing in again.

## Help

Ask in the [issues](https://github.com/andrewnicols/ma-abc-listen/issues) of this repository, not
at Music Assistant or the ABC. Never include your password, the API key or a full log without
reading it first.

## Development

You need [uv](https://docs.astral.sh/uv/) and ffmpeg 8 or newer, or the development container.

```sh
uv sync
scripts/run.sh                    # a server on http://localhost:8095 with this provider
uv run pytest                     # tests on a real server; the ABC is replaced
python3 scripts/check_api.py      # asks the ABC itself; needs the API key
uv run ruff check . && uv run ruff format . && uv run mypy && uv run codespell
```

`uv run pre-commit install` runs the checks on every commit. [AGENTS.md](AGENTS.md) explains how the
service of the ABC works. To release, publish a GitHub release whose tag is the version, such as
`v1.0.0`.

## Licence

[Apache-2.0](LICENSE)
