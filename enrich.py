"""Complete music metadata lookup (album, year, genre, track, cover, lyrics).

Sources, in order: the iTunes Search API (rich tags) and Deezer (cover and
album fallback). Lyrics come from LRCLIB (plain and synced LRC), with
Lyrics.ovh as a plain-text fallback. All are public and need no API key.
MusicBrainz is not used because it rate-limits hard and was returning 503.

``lookup(artist, title)`` returns a dict with the generic field names from
``metadata.FIELDS`` plus ``cover_url``, or an empty dict when nothing matches.
``lookup_lyrics(artist, title)`` returns plain/synced lyrics with their source,
or an empty dict when nothing matches; network failures raise ``ValueError``.
"""

from __future__ import annotations

import base64
import difflib
import json
import re
import threading
import time
import unicodedata
import urllib.error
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


try:  # optional: keep-alive + automatic gzip when requests is installed
    import requests as _requests
except Exception:  # noqa: BLE001 - optional dependency
    _requests = None

_HTTP_SESSION: Any = None
_HTTP_LOCK = threading.Lock()


def _get_http_session() -> Any:
    global _HTTP_SESSION
    if _requests is None:
        return None
    if _HTTP_SESSION is None:
        session = _requests.Session()
        session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        _HTTP_SESSION = session
    return _HTTP_SESSION


def _fetch_json(url: str) -> Any:
    session = _get_http_session()
    if session is not None:
        with _HTTP_LOCK:
            response = session.get(url, timeout=TIMEOUT)
            status = response.status_code
            reason = response.reason or "HTTP error"
            headers = response.headers
            text = response.text
        if status >= 400:
            raise urllib.error.HTTPError(url, status, reason, headers, None)
        return json.loads(text)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - fixed https hosts
        raw = response.read()
        if (response.headers.get("Content-Encoding") or "").lower() == "gzip":
            import gzip

            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8", "replace"))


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


# --------------------------------------------------------------------- lyrics
LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
LYRICS_OVH_URL = "https://api.lyrics.ovh/v1/"
_TIMESTAMP_RE = re.compile(r"\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]")
_LRC_TAG_RE = re.compile(
    r"^\s*\[(?:ar|al|ti|by|offset|re|ve|au|length|tool):[^\]]*\]\s*$",
    re.IGNORECASE,
)
_INLINE_TS_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
_BRACKET_RE = re.compile(r"[\(\[\{]([^\)\]\}]*)[\)\]\}]")
_BRACKET_NOISE_RE = re.compile(
    r"\b(?:official|officiel|video|vidéo|audio|lyrics?|paroles?|clip|"
    r"visualizer|remaster(?:ed)?|hd|hq|4k|mv|m/v|explicit|clean|"
    r"radio edit|short edit|feat|ft|featuring|with|prod|topic)\b",
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"\s+[-–—|]\s+(?:clip|officiel|official|video|vidéo|audio|lyrics?|"
    r"paroles?|visualizer|remaster(?:ed)?).*$",
    re.IGNORECASE,
)
_TRAILING_WORDS_RE = re.compile(
    r"\s+(?:clip\s+officiel|official\s+(?:video|audio|music\s+video)|"
    r"lyrics?|paroles?|audio(?:\s+officiel)?|video(?:\s+officiel)?)\s*$",
    re.IGNORECASE,
)
_SPLIT_TITLE_RE = re.compile(r"\s+[-–—|]\s+")
_ARTIST_SUFFIX_RE = re.compile(
    r"\s*(?:[-–—|]\s*)?\b(?:topic|vevo|officiel|official|tv|music)\b\s*$",
    re.IGNORECASE,
)
_ARTIST_SPLIT_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring|avec|with|x|&)\s+|[,;/]\s*",
    re.IGNORECASE,
)


def _clean_text(text: Any) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def lrc_to_plain(text: str) -> str:
    """Strip LRC timestamps/metadata tags and keep the readable lines."""
    lines = []
    for line in _clean_text(text).splitlines():
        if _LRC_TAG_RE.match(line):
            continue
        cleaned = _INLINE_TS_RE.sub("", _TIMESTAMP_RE.sub("", line)).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines).strip()


def _tidy(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").replace("\u2019", "'").replace("\u2018", "'")).strip()


def _clean_title(title: str) -> str:
    """Drop YouTube noise such as ``(Clip officiel)`` or ``(Paroles/Lyrics)``."""
    text = _tidy(title)

    def drop_noise_bracket(match: re.Match[str]) -> str:
        return " " if _BRACKET_NOISE_RE.search(match.group(1)) else match.group(0)

    previous = None
    while previous != text:
        previous = text
        text = _BRACKET_RE.sub(drop_noise_bracket, text)
    text = _TRAILING_NOISE_RE.sub("", text)
    previous = None
    while previous != text:
        previous = text
        text = _TRAILING_WORDS_RE.sub("", text)
    return _tidy(text) or _tidy(title)


def _clean_artist(artist: str) -> str:
    text = _tidy(artist)
    text = _ARTIST_SPLIT_RE.split(text, maxsplit=1)[0]
    text = _ARTIST_SUFFIX_RE.sub("", text)
    return _tidy(text) or _tidy(artist)


def _lyrics_inputs(artist: str, title: str) -> dict[str, str]:
    original_artist = _tidy(artist)
    original_title = _tidy(title)
    clean_artist = _clean_artist(original_artist)
    clean_title = _clean_title(original_title)

    artist_out, title_out = clean_artist, clean_title
    parts = _SPLIT_TITLE_RE.split(clean_title, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip() and len(parts[0]) <= 60:
        left, right = _tidy(parts[0]), _tidy(parts[1])
        if not original_artist:
            artist_out = _clean_artist(left) or clean_artist
            title_out = right
        elif _similarity(original_artist, left) >= 0.5:
            title_out = right
        elif _similarity(original_artist, right) >= 0.5:
            # Reversed "Title - Artist" uploads.
            title_out = left

    return {
        "artist": artist_out,
        "title": title_out,
        "original_artist": original_artist,
        "original_title": original_title,
    }


def _artist_similarity(left: str, right: str) -> float:
    left_n, right_n = _normalize(left), _normalize(right)
    if not left_n or not right_n:
        return 0.0
    if left_n == right_n:
        return 1.0
    if left_n in right_n or right_n in left_n:
        return 0.9
    left_tokens, right_tokens = set(left_n.split()), set(right_n.split())
    overlap = len(left_tokens & right_tokens) / max(1, min(len(left_tokens), len(right_tokens)))
    return max(
        difflib.SequenceMatcher(None, left_n, right_n).ratio(),
        0.85 * overlap,
    )


def _fetch_json_retry(url: str, attempts: int = 3) -> Any:
    """Retry transient network errors (connection resets, timeouts) / 429-5xx."""
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            return _fetch_json(url)
        except urllib.error.HTTPError as exc:
            last_error = exc
            if attempt < attempts - 1 and exc.code in (429, 500, 502, 503, 504):
                time.sleep(0.25 * (attempt + 1))
                continue
            raise
        except Exception as exc:  # noqa: BLE001 - reset/timeout/DNS/requests errors vary
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(0.25 * (attempt + 1))
                continue
            raise
    if last_error is not None:
        raise last_error
    return None


def _lyrics_score(
    item: dict[str, Any],
    artist: str,
    title: str,
    album: str,
    duration: float | None,
) -> tuple[float, float]:
    name = str(item.get("trackName") or item.get("name") or "")
    author = str(item.get("artistName") or "")
    title_sim = _similarity(title, name)
    artist_sim = _artist_similarity(artist, author) if artist else 0.0
    score = 0.65 * title_sim + 0.35 * artist_sim
    album_name = str(item.get("albumName") or "")
    if album and album_name:
        score += 0.05 * _similarity(album, album_name)
    item_duration = item.get("duration")
    if duration and item_duration:
        try:
            diff = abs(float(item_duration) - float(duration))
        except (TypeError, ValueError):
            diff = None
        if diff is not None:
            if diff <= 3:
                score += 0.08
            elif diff > 20:
                score -= 0.05
    if item.get("syncedLyrics"):
        score += 0.02
    if item.get("plainLyrics"):
        score += 0.02
    return score, title_sim


def _pick_lrclib(
    payload: Any,
    artist: str,
    title: str,
    album: str,
    duration: float | None,
) -> dict[str, Any]:
    candidates = [
        item for item in (payload or [])
        if isinstance(item, dict)
        and (
            str(item.get("plainLyrics") or "").strip()
            or str(item.get("syncedLyrics") or "").strip()
            or item.get("instrumental")
        )
    ]
    if not candidates:
        return {}

    best = None
    best_key = (0.0, 0.0)
    for item in candidates:
        key = _lyrics_score(item, artist, title, album, duration)
        if key[0] > best_key[0]:
            best, best_key = item, key
    if not best or best_key[0] < 0.55 or best_key[1] < 0.5:
        return {}
    # A same-title song by a completely different artist is a wrong match.
    if artist and _artist_similarity(artist, str(best.get("artistName") or "")) < 0.35:
        return {}

    match = {
        "source": "LRCLIB",
        "title": str(best.get("trackName") or title),
        "artist": str(best.get("artistName") or artist),
        "album": str(best.get("albumName") or ""),
        "duration": best.get("duration") or None,
    }
    if best.get("instrumental"):
        return {**match, "instrumental": True, "lyrics": "", "synced_lyrics": ""}

    plain = _clean_text(best.get("plainLyrics"))
    synced = _clean_text(best.get("syncedLyrics"))
    if not plain and synced:
        plain = lrc_to_plain(synced)
    if not plain and not synced:
        return {}
    return {**match, "instrumental": False, "lyrics": plain, "synced_lyrics": synced}


def _lrclib_attempts(artist: str, title: str) -> list[dict[str, str]]:
    attempts: list[dict[str, str]] = []
    seen: set[tuple[tuple[str, str], ...]] = set()

    def add(params: dict[str, str]) -> None:
        params = {key: value for key, value in params.items() if value}
        if not params:
            return
        key = tuple(sorted(params.items()))
        if key not in seen:
            seen.add(key)
            attempts.append(params)

    if title:
        if artist:
            add({"track_name": title, "artist_name": artist})
            # Without the artist constraint: a wrong YouTube channel tag must
            # not hide an otherwise exact title match.
            add({"track_name": title})
            add({"q": f"{title} {artist}"})
        else:
            add({"track_name": title})
    return attempts


def _search_lrclib(
    artist: str,
    title: str,
    album: str = "",
    duration: float | None = None,
    canonical_box: dict[str, Any] | None = None,
) -> dict[str, Any]:
    inputs = _lyrics_inputs(artist, title)
    query_artist = inputs["artist"]
    query_title = inputs["title"]

    # Always query with the cleaned title and WITHOUT album_name: LRCLIB treats
    # album_name as a strict filter, and album tags rarely match its database.
    for params in _lrclib_attempts(query_artist, query_title):
        url = LRCLIB_SEARCH_URL + "?" + urllib.parse.urlencode(params)
        payload = _fetch_json_retry(url)
        found = _pick_lrclib(payload, query_artist, query_title, album, duration)
        if found:
            return found

    # Retry with the canonical spelling from iTunes ("N'y pense plus", etc.).
    canonical = _canonical_track(query_artist, query_title)
    if canonical_box is not None:
        canonical_box["value"] = canonical
    if canonical:
        can_artist = _clean_artist(canonical["artist"])
        can_title = _clean_title(canonical["title"])
        can_album = _tidy(canonical.get("album"))
        can_duration = canonical.get("duration") or duration
        if (can_artist, can_title) != (query_artist, query_title):
            can_attempts = _lrclib_attempts(can_artist, can_title)
            if can_artist:
                # Only the canonical structured query is needed here.
                can_attempts = [{"track_name": can_title, "artist_name": can_artist}]
            for params in can_attempts:
                url = LRCLIB_SEARCH_URL + "?" + urllib.parse.urlencode(params)
                payload = _fetch_json_retry(url)
                found = _pick_lrclib(payload, can_artist, can_title, can_album, can_duration)
                if found:
                    return found
    return {}


def _canonical_track(artist: str, title: str) -> dict[str, Any] | None:
    if not title:
        return None
    try:
        results = _search_itunes(artist, title)
    except Exception:  # noqa: BLE001 - optional spelling fix
        return None
    pool = [
        item for item in results
        if _similarity(title, item.get("title", "")) >= 0.55
        and (
            not artist
            or _artist_similarity(artist, item.get("artist", "")) >= 0.35
        )
    ]
    if not pool:
        return None
    best = max(pool, key=lambda item: item.get("_match", 0))
    if best.get("_match", 0) < 0.55 or _similarity(title, best.get("title", "")) < 0.55:
        return None
    return {
        "artist": str(best.get("artist") or ""),
        "title": str(best.get("title") or ""),
        "album": str(best.get("album") or ""),
        "duration": None,
    }


def _search_lyrics_ovh(artist: str, title: str) -> dict[str, Any]:
    url = (
        LYRICS_OVH_URL
        + urllib.parse.quote(artist, safe="")
        + "/"
        + urllib.parse.quote(title, safe="")
    )
    payload = _fetch_json(url)
    text = _clean_text((payload or {}).get("lyrics"))
    if not text:
        return {}
    return {
        "source": "Lyrics.ovh",
        "title": title,
        "artist": artist,
        "album": "",
        "duration": None,
        "instrumental": False,
        "lyrics": text,
        "synced_lyrics": "",
    }


def lookup_lyrics(
    artist: str,
    title: str,
    album: str = "",
    duration: float | None = None,
) -> dict[str, Any]:
    """Find lyrics for a track. Returns ``{}`` when nothing matches.

    Raises ``ValueError`` when every online service is unreachable so the UI
    can show a clear network error instead of pretending there is no match.
    """
    artist = str(artist or "").strip()
    title = str(title or "").strip()
    album = str(album or "").strip()
    if not title:
        return {}
    try:
        duration_value = float(duration) if duration not in (None, "") else None
    except (TypeError, ValueError):
        duration_value = None
    if duration_value is not None and duration_value <= 0:
        duration_value = None

    failures: list[str] = []
    any_success = False
    canonical_box: dict[str, Any] = {}

    try:
        found = _search_lrclib(artist, title, album, duration_value, canonical_box)
        any_success = True
        if found:
            return found
    except urllib.error.HTTPError as exc:
        failures.append(f"LRCLIB HTTP {exc.code}")
    except Exception as exc:  # noqa: BLE001 - network/JSON errors vary
        failures.append(f"LRCLIB: {exc}")

    inputs = _lyrics_inputs(artist, title)
    ovh_pairs: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def add_ovh_pair(ovh_artist: str, ovh_title: str) -> None:
        pair = (_tidy(ovh_artist), _tidy(ovh_title))
        if pair[0] and pair[1] and pair not in seen_pairs:
            seen_pairs.add(pair)
            ovh_pairs.append(pair)

    add_ovh_pair(inputs["artist"], inputs["title"])
    canonical = canonical_box.get("value") or {}
    if canonical:
        add_ovh_pair(_clean_artist(canonical.get("artist", "")), _clean_title(canonical.get("title", "")))
    if inputs["original_artist"]:
        add_ovh_pair(_clean_artist(inputs["original_artist"]), inputs["title"])

    for ovh_artist, ovh_title in ovh_pairs:
        try:
            found = _search_lyrics_ovh(ovh_artist, ovh_title)
            any_success = True
            if found:
                return found
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                any_success = True  # service answered: no lyrics for this track
            else:
                failures.append(f"Lyrics.ovh HTTP {exc.code}")
        except Exception as exc:  # noqa: BLE001 - network/JSON errors vary
            failures.append(f"Lyrics.ovh: {exc}")

    if not any_success and failures:
        raise ValueError(
            "Service de paroles injoignable (LRCLIB / Lyrics.ovh) : vérifiez "
            "votre connexion Internet et réessayez."
        )
    return {}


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
