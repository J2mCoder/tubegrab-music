"""Complete music metadata lookup (album, year, genre, track, cover).

Sources, in order: the iTunes Search API (rich tags) and Deezer (cover and
album fallback). Both are public and need no API key. MusicBrainz is not used
because it rate-limits hard and was returning 503.

``lookup(artist, title)`` returns a dict with the generic field names from
``metadata.FIELDS`` plus ``cover_url``, or an empty dict when nothing matches.
"""

from __future__ import annotations

import base64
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
def _candidates(artist: str, title: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for adapter in (_search_itunes, _search_deezer):
        try:
            found.extend(adapter(artist, title))
        except Exception:  # noqa: BLE001 - lookup is best effort
            continue
    return found


def _rank(item: dict[str, Any]) -> float:
    bonus = (0.1 if item.get("cover_url") else 0) + (0.05 if item.get("album") else 0)
    return item.get("_match", 0) + bonus


def _best(artist: str, title: str, require_cover: bool = False) -> dict[str, Any]:
    pool = [c for c in _candidates(artist, title) if not require_cover or c.get("cover_url")]
    if not pool:
        return {}
    best = max(pool, key=_rank)
    if best.get("_match", 0) < 0.55 or _similarity(title, best.get("title", "")) < 0.5:
        return {}
    return best


def _clean_result(item: dict[str, Any]) -> dict[str, Any]:
    item.pop("_match", None)
    item.pop("source", None)
    return {key: value for key, value in item.items() if value}


def lookup(artist: str, title: str, album: str = "") -> dict[str, Any]:
    """Find complete metadata for a track. Returns ``{}`` when unsure."""
    artist = str(artist or "").strip()
    title = str(title or "").strip()
    if not title:
        return {}
    best = _best(artist, title)
    return _clean_result(dict(best)) if best else {}


def lookup_info(artist: str, title: str) -> dict[str, Any]:
    """Like ``lookup`` but without the cover (tags only)."""
    artist = str(artist or "").strip()
    title = str(title or "").strip()
    if not title:
        return {}
    best = _best(artist, title)
    if not best:
        return {}
    result = _clean_result(dict(best))
    result.pop("cover_url", None)
    return result


def lookup_cover(artist: str, title: str, album: str = "") -> str:
    """Find only the cover art URL (by track first, then by album)."""
    artist = str(artist or "").strip()
    title = str(title or "").strip()
    album = str(album or "").strip()

    if title:
        best = _best(artist, title, require_cover=True)
        if best.get("cover_url"):
            return str(best["cover_url"])

    if album:
        pool = [c for c in _candidates(artist, album) if c.get("cover_url")]
        if pool:
            def score(item: dict[str, Any]) -> float:
                return (
                    0.6 * _similarity(album, item.get("album", ""))
                    + 0.4 * _similarity(artist, item.get("artist", ""))
                )

            best = max(pool, key=score)
            if score(best) >= 0.5:
                return str(best["cover_url"])

    return ""


def fetch_image(url: str) -> dict[str, Any]:
    """Download an image and return it as base64 with its mime type."""
    url = str(url or "").strip()
    if not url.startswith(("https://", "http://")):
        raise ValueError("URL d'image invalide.")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - online cover lookup
        data = response.read(8 * 1024 * 1024)
        content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip()

    if not data:
        raise ValueError("Image vide.")

    if content_type.startswith("image/"):
        mime = content_type
    elif data.startswith(b"\x89PNG"):
        mime = "image/png"
    elif data.startswith(b"\xff\xd8"):
        mime = "image/jpeg"
    elif data[:4] == b"RIFF":
        mime = "image/webp"
    else:
        mime = "image/jpeg"

    return {
        "cover_url": url,
        "cover_base64": base64.b64encode(data).decode("ascii"),
        "mime": mime,
    }
