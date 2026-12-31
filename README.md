# Random Album Picker

A single static page that picks a random album from [`albums.csv`](./albums.csv), shows its cover art, and lets you either roll again (`Space` or `R`) or open it in Spotify.

## Updating the list

Edit `albums.csv` with columns:

```csv
artist,album,spotify_link,thumbnail,source
```

- `spotify_link`: a direct `https://open.spotify.com/album/...` URL (or a Spotify search URL). If left blank, the page automatically links to a Spotify search for the artist and album.
- `thumbnail`: optional cover image URL. If left blank or unreachable, a placeholder is shown.
- `source`: optional label (e.g. `TNM 2026`) shown beneath the artist name when present.

## Local preview

```bash
python3 -m http.server
```

Then open http://localhost:8000.
