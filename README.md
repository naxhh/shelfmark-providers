# shelfmark-providers

My providers for [Shelfmark](https://github.com/calibrain/shelfmark): release sources and metadata
providers that live outside the Shelfmark repository. Each top-level folder is one provider, with
a `provider.json` manifest and an `__init__.py`.

> A provider is code that runs inside Shelfmark with its permissions: it can read your settings,
> API keys and users database and reach your network. Nothing reviews it. Only add providers you
> trust. The plugin API (`shelfmark.plugin_api`, version 0) is unstable and may break between
> Shelfmark releases.

| Provider | What |
|---|---|
| [`telegram`](telegram/) | Search the files in Telegram chats and download them, through a telegram-bridge service |

## Using one

Copy the provider's folder into Shelfmark's `/config/providers/` and list its id in
`/config/providers/.state.json` (`{"enabled": ["telegram"]}`), then restart. A provider is off
until it is listed. Each provider's README says what else it needs.

This needs a Shelfmark build with provider support
([naxhh/shelfmark#3](https://github.com/naxhh/shelfmark/pull/3), not in a release yet).

## Tests

The tests import Shelfmark, so they run from a Shelfmark checkout that has provider support:

```sh
cd /path/to/shelfmark
PYTHONPATH=. uv run pytest -p no:cacheprovider --rootdir /path/to/shelfmark-providers \
  -c pyproject.toml /path/to/shelfmark-providers/tests
```
