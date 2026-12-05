"""Music search adapters: YouTube (yt-dlp), Internet Archive and Jamendo.

Every adapter returns a list of normalized results::

    {
        "source": "youtube" | "archive" | "jamendo",
        "id": str,
        "title": str,
        "artist": str,
        "album": str,
        "duration": float | None,
        "thumbnail": str,
        "url": str,          # URL handed to the downloader
    }

Jamendo needs a free API key (https://devportal.jamendo.com) in the
``JAMENDO_CLIENT_ID`` environment variable; the other sources work as-is.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from typing import Any

import yt_dlp

SOURCE_LABELS = {
    "youtube": "YouTube",
    "archive": "Internet Archive",
    "jamendo": "Jamendo",
}

USER_AGENT = "TubeGrab-Music/1.0 (+local app)"


def _fetch_json(url: str, timeout: int = 25) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https hosts
        return json.loads(response.read().decode("utf-8", "replace"))


def _clean(value: Any) -> str:
    if isinstance(value, list):
        value = ", ".join(str(item) for item in value if item)
    return str(value or "").strip()


# -------------------------------------------------------------------- YouTube
def _search_youtube(query: str, limit: int) -> list[dict[str, Any]]:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
        "socket_timeout": 30,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)

    results = []
    for entry in (info or {}).get("entries") or []:
        if not entry:
            continue
        video_id = entry.get("id") or ""
        if not video_id:
            continue
        # Force a JPEG thumbnail: YouTube often serves WebP, which most music
        # players cannot display as embedded cover art.
        thumbnail = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"

        title = _clean(entry.get("title")) or "Sans titre"
        artist, track = _split_artist(title)
        results.append({
            "source": "youtube",
            "id": video_id,
            "title": track or title,
            "artist": artist or _clean(entry.get("uploader") or entry.get("channel")),
            "album": "",
            "duration": entry.get("duration"),
            "thumbnail": thumbnail,
            "url": f"https://www.youtube.com/watch?v={video_id}",
        })
    return results


def _split_artist(title: str) -> tuple[str, str]:
    """Split a YouTube title like ``Artist - Track (Official Video)``."""
    cleaned = title
    for noise in (
        "(Official Video)", "[Official Video]", "(Official Music Video)",
        "[Official Music Video]", "(Official Audio)", "[Official Audio]",
        "(Clip officiel)", "[Clip officiel]", "(Lyrics)", "[Lyrics]",
        "(Audio)", "[Audio]", "(Visualizer)", "[Visualizer]",
    ):
        cleaned = cleaned.replace(noise, " ")
    cleaned = " ".join(cleaned.split())

    for separator in (" - ", " – ", " — ", " | "):
        if separator in cleaned:
            artist, track = cleaned.split(separator, 1)
            if artist.strip() and track.strip():
                return artist.strip(), track.strip()

    return "", cleaned


# ------------------------------------------------------------- Internet Archive
def _search_archive(query: str, limit: int) -> list[dict[str, Any]]:
    params = {
        "q": f'mediatype:audio AND ({query})',
        "fl[]": ["identifier", "title", "creator", "year"],
        "rows": str(limit),
        "page": "1",
        "output": "json",
        "sort[]": "downloads desc",
    }
    url = "https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(params, doseq=True)
    payload = _fetch_json(url)
    docs = ((payload or {}).get("response") or {}).get("docs") or []

    results = []
    for doc in docs:
        identifier = _clean(doc.get("identifier"))
        if not identifier:
            continue
        results.append({
            "source": "archive",
            "id": identifier,
            "title": _clean(doc.get("title")) or identifier,
            "artist": _clean(doc.get("creator")),
            "album": "",
            "duration": None,
            "thumbnail": f"https://archive.org/services/img/{identifier}",
            "url": f"https://archive.org/details/{identifier}",
        })
    return results


# --------------------------------------------------------------------- Jamendo
def jamendo_client_id() -> str:
    return str(os.environ.get("JAMENDO_CLIENT_ID") or "").strip()


def _search_jamendo(query: str, limit: int) -> list[dict[str, Any]]:
    client_id = jamendo_client_id()
    if not client_id:
        raise ValueError(
            "Jamendo nécessite une clé API gratuite : créez un compte sur devportal.jamendo.com "
            "et définissez JAMENDO_CLIENT_ID."
        )

    params = {
        "client_id": client_id,
        "format": "json",
        "limit": str(limit),
        "search": query,
        "audioformat": "mp32",
        "include": "musicinfo",
    }
    url = "https://api.jamendo.com/v3.0/tracks/?" + urllib.parse.urlencode(params)
    payload = _fetch_json(url)
    if (payload or {}).get("headers", {}).get("status") == "failed":
        message = (payload.get("headers") or {}).get("error_message") or "requête refusée"
        raise ValueError(f"Jamendo : {message}")

    results = []
    for track in (payload or {}).get("results") or []:
        audio_url = _clean(track.get("audio")) or _clean(track.get("audiodownload"))
        if not audio_url:
            continue
        results.append({
            "source": "jamendo",
            "id": str(track.get("id") or ""),
            "title": _clean(track.get("name")) or "Sans titre",
            "artist": _clean(track.get("artist_name")),
            "album": _clean(track.get("album_name")),
            "duration": track.get("duration"),
            "thumbnail": _clean(track.get("image")) or _clean(track.get("album_image")),
            "url": audio_url,
        })
    return results


# ---------------------------------------------------------------------- public
def search(query: str, source: str = "youtube", limit: int = 12) -> list[dict[str, Any]]:
    query = str(query or "").strip()
    if not query:
        raise ValueError("Recherche vide.")
    limit = max(1, min(int(limit or 12), 25))

    if source == "archive":
        return _search_archive(query, limit)
    if source == "jamendo":
        return _search_jamendo(query, limit)
    return _search_youtube(query, limit)


def health() -> dict[str, Any]:
    return {
        "sources": list(SOURCE_LABELS),
        "jamendo": bool(jamendo_client_id()),
    }
