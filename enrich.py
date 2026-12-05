"""Complete music metadata lookup (album, year, genre, track, cover).

Sources, in order: the iTunes Search API (rich tags) and Deezer (cover and
album fallback). Both are public and need no API key. MusicBrainz is not used
because it rate-limits hard and was returning 503.

``lookup(artist, title)`` returns a dict with the generic field names from
``metadata.FIELDS`` plus ``cover_url``, or an empty dict when nothing matches.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
import urllib.parse
import urllib.request
from typing import Any

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TubeGrabMusic/1.0"
TIMEOUT = 15

NOISE = re.compile(
    r"\b(official|video|audio|lyrics?|clip|remaster(ed)?|hd|hq|4k|mv|m/v|"
    r"visualizer|explicit|clean|radio edit|short edit)\b",
    re.IGNORECASE,
)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.lower()
    text = re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", " ", text)
    text = NOISE.sub(" ", text)
    text = re.sub(r"\b(feat|ft|featuring)\.?\s+.+$", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _similarity(left: str, right: str) -> float:
    left, right = _normalize(left), _normalize(right)
    if not left or not right:
        return 0.0
    return difflib.SequenceMatcher(None, left, right).ratio()


def _fetch_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - fixed https hosts
        return json.loads(response.read().decode("utf-8", "replace"))


def _pair(number: Any, total: Any) -> str:
    if not number:
        return ""
    return f"{number}/{total}" if total else str(number)


# ---------------------------------------------------------------------- iTunes
def _search_itunes(artist: str, title: str) -> list[dict[str, Any]]:
    term = " ".join(part for part in (artist, title) if part)
    params = {"term": term, "entity": "song", "limit": "8", "media": "music"}
    payload = _fetch_json("https://itunes.apple.com/search?" + urllib.parse.urlencode(params))

    results = []
    for item in (payload or {}).get("results") or []:
        name = str(item.get("trackName") or "")
        author = str(item.get("artistName") or "")
        artwork = str(item.get("artworkUrl100") or "")
        if artwork:
            artwork = re.sub(r"/\d+x\d+bb\.jpg$", "/600x600bb.jpg", artwork)
        year = str(item.get("releaseDate") or "")[:4]
        results.append({
            "source": "itunes",
            "title": name,
            "artist": author,
            "album": str(item.get("collectionName") or ""),
            "albumartist": str(item.get("collectionArtistName") or author),
            "year": year,
            "genre": str(item.get("primaryGenreName") or ""),
            "track": _pair(item.get("trackNumber"), item.get("trackCount")),
            "disc": _pair(item.get("discNumber"), item.get("discCount")),
            "cover_url": artwork,
            "_match": 0.65 * _similarity(title, name) + 0.35 * _similarity(artist, author),
        })
    return results


# ---------------------------------------------------------------------- Deezer
def _search_deezer(artist: str, title: str) -> list[dict[str, Any]]:
    query = " ".join(part for part in (artist, title) if part)
    payload = _fetch_json("https://api.deezer.com/search?" + urllib.parse.urlencode({"q": query, "limit": "8"}))

    results = []
    for item in (payload or {}).get("data") or []:
        album = item.get("album") or {}
        author = str((item.get("artist") or {}).get("name") or "")
        name = str(item.get("title") or "")
        results.append({
            "source": "deezer",
            "title": name,
            "artist": author,
            "album": str(album.get("title") or ""),
            "albumartist": author,
            "year": "",
            "genre": "",
            "track": "",
            "disc": "",
            "cover_url": str(album.get("cover_big") or album.get("cover_xl") or ""),
            "_match": 0.65 * _similarity(title, name) + 0.35 * _similarity(artist, author),
        })
    return results


# ---------------------------------------------------------------------- public
def lookup(artist: str, title: str, album: str = "") -> dict[str, Any]:
    """Find complete metadata for a track. Returns ``{}`` when unsure."""
    artist = str(artist or "").strip()
    title = str(title or "").strip()
    if not title:
        return {}

    candidates: list[dict[str, Any]] = []
    for adapter in (_search_itunes, _search_deezer):
        try:
            candidates.extend(adapter(artist, title))
        except Exception:  # noqa: BLE001 - lookup is best effort
            continue

    if not candidates:
        return {}

    # Prefer a good match that also has a cover and an album name.
    def rank(item: dict[str, Any]) -> float:
        bonus = (0.1 if item.get("cover_url") else 0) + (0.05 if item.get("album") else 0)
        return item.get("_match", 0) + bonus

    best = max(candidates, key=rank)
    if best.get("_match", 0) < 0.55 or _similarity(title, best.get("title", "")) < 0.5:
        return {}

    best.pop("_match", None)
    best.pop("source", None)
    return {key: value for key, value in best.items() if value}
