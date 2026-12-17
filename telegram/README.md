# Telegram provider

Searches the file names of ebooks and audiobooks in Telegram chats and downloads them, through
a telegram-bridge service (a small read-only HTTP bridge to Telegram chats; its API is
`telegram_bridge/openapi.yaml` in that project). It is a Shelfmark *provider*: it needs a
Shelfmark with provider support (`/config/providers/`) and runs with Shelfmark's permissions.

## Install

1. Put this folder in Shelfmark's providers folder, so it ends up as
   `/config/providers/telegram/provider.json`, and turn it on by listing it in
   `/config/providers/.state.json`:

   ```json
   { "enabled": ["telegram"] }
   ```

   The bridge's download folder must be visible to Shelfmark at the same path:

   ```yaml
   shelfmark:
     volumes:
       - /srv/telegram-downloads:/downloads          # the bridge's TG_DOWNLOAD_DIR, same path
   ```

2. Restart Shelfmark, open Settings > Telegram, enable it, check the bridge URL
   (default `http://telegram-bridge:8080`) and press **Test bridge**.
3. Optionally list the chats to search (id, `@username` or part of the title). Empty means every
   group and channel the account belongs to.

## How it works

- **Search**: `POST /search` with the title candidates (main title and translations), the author
  and the supported formats. A query typed by the user goes alone. The bridge scores file names;
  hits under *Minimum match* are dropped, and **Search wider** lowers it by 20 points.
  Rate limits and an invalid Telegram session come back as a message in the release list.
- **Indexing**: the bridge searches a local index of each chat and builds it the first time a
  chat is named (about a minute for a large chat). Until then a search with no hits says the
  bridge is still indexing instead of "no releases"; try again shortly. **Test bridge** shows
  how many files are indexed.
- **Download**: `POST /download`, then poll the job (queue, Telegram wait and progress are
  reported to the queue sidebar). The bridge writes the file into its download folder and
  Shelfmark copies it from there, so both containers must see that folder at the same path.
  A file reported outside the configured folder is refused (symlinks resolved).
- **Cleanup**: the bridge's copy is deleted once Shelfmark has imported the file, or when the
  download is cancelled or fails. The bridge's retention sweep is the backstop.
- The bridge has no credentials, so nothing secret is stored by this source. Requests to it
  ignore `HTTP_PROXY`; it is meant to be on the private stack network.

## Not covered

Single-file downloads only (no packs). Jobs live in the bridge's memory: a bridge restart during
a download makes the source start the job again (twice at most).
