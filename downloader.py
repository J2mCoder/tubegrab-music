"""yt-dlp integration: metadata extraction and download jobs with live progress.

The module is intentionally dependency-free apart from yt-dlp itself so the app
stays easy to run on a fresh machine.
"""

from __future__ import annotations

import base64
import glob
import importlib.util
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import yt_dlp

import enrich

try:
    import metadata
except ImportError:  # mutagen not installed yet: music tagging is disabled
    metadata = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.path.abspath(os.environ.get("DOWNLOAD_DIR", os.path.join(BASE_DIR, "downloads")))
FFMPEG_DIR = os.path.abspath(os.environ.get("FFMPEG_DIR", os.path.join(BASE_DIR, "bin")))

os.makedirs(DOWNLOAD_DIR, exist_ok=True)

MEDIA_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv",
    ".mp3", ".m4a", ".flac", ".opus", ".ogg", ".wav", ".aac",
}

# Music downloads: requested format -> (ffmpeg codec, quality)
MUSIC_FORMATS = {
    "mp3": ("mp3", "320"),
    "m4a": ("m4a", "0"),
    "flac": ("flac", "0"),
    "ogg": ("vorbis", "6"),
}

HEIGHT_LABELS = {
    4320: "8K", 2160: "4K", 1440: "2K", 1080: "Full HD",
    720: "HD", 480: "SD", 360: "SD", 240: "Low", 144: "Low",
}


class DownloadCancelled(Exception):
    """Raised from the progress hook to abort a running yt-dlp download."""


def find_ffmpeg() -> str | None:
    """Return the directory holding ffmpeg, or None when unavailable."""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    candidates = [
        os.path.join(FFMPEG_DIR, exe),
        os.path.join(BASE_DIR, exe),
        os.path.join(BASE_DIR, "ffmpeg", "bin", exe),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return os.path.dirname(candidate)

    on_path = shutil.which("ffmpeg")
    if on_path:
        return os.path.dirname(on_path)

    return None


FFMPEG_LOCATION = find_ffmpeg()

# Browsers yt-dlp can read cookies from (lowercase identifiers).
BROWSERS = ("chrome", "chromium", "edge", "firefox", "brave", "opera", "vivaldi", "safari")

# Error fragments that usually mean a site is blocking the request (bot check,
# login wall, rate limit). We retry those once with browser impersonation.
BLOCK_HINTS = (
    "sign in to confirm", "not a bot", "captcha", "http error 403",
    "http error 429", "login required", "requires authentication",
    "private video", "unable to extract", "consent", "blocked",
)


def has_curl_cffi() -> bool:
    """True when the optional impersonation backend is installed."""
    return importlib.util.find_spec("curl_cffi") is not None


def find_cookies_file() -> str | None:
    """Return cookies.txt (env var or project root) when present."""
    candidates = [os.environ.get("COOKIES_FILE"), os.path.join(BASE_DIR, "cookies.txt")]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return None


def _impersonate_target():
    from yt_dlp.networking.impersonate import ImpersonateTarget

    return ImpersonateTarget(client="chrome")


def _common_opts(browser: str | None = None, proxy: str | None = None,
                 impersonate: bool = False) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 30,
    }

    browser = str(browser or "").strip().lower()
    if browser in BROWSERS:
        opts["cookiesfrombrowser"] = (browser,)

    cookies = find_cookies_file()
    if cookies:
        opts["cookiefile"] = cookies

    proxy = str(proxy or "").strip()
    if proxy:
        opts["proxy"] = proxy

    if impersonate and has_curl_cffi():
        opts["impersonate"] = _impersonate_target()

    return opts


def _extract(url: str, opts: dict[str, Any], download: bool) -> dict[str, Any]:
    """Run yt-dlp, dropping impersonation if the target is unavailable."""
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=download)
    except Exception as exc:  # noqa: BLE001 - only retry the specific case
        if opts.get("impersonate") and "impersonate target" in str(exc).lower():
            opts = {key: value for key, value in opts.items() if key != "impersonate"}
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(url, download=download)
        raise


def _looks_blocked(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(hint in message for hint in BLOCK_HINTS)


def _estimate_size(fmt: dict[str, Any], duration: float | None) -> int | None:
    """Best-effort size in bytes for a format."""
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if size:
        return int(size)
    tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr")
    if tbr and duration:
        return int(float(tbr) * 1000 / 8 * duration)
    return None


def _is_media_format(fmt: dict[str, Any]) -> bool:
    return fmt.get("vcodec") not in (None, "none") or fmt.get("acodec") not in (None, "none")


def get_info(url: str, browser: str | None = None, proxy: str | None = None) -> dict[str, Any]:
    """Fetch metadata (no download) for a video URL."""
    opts = _common_opts(browser, proxy)
    opts["skip_download"] = True
    opts["extract_flat"] = False

    used_impersonate = False
    try:
        info = _extract(url, opts, download=False)
    except Exception as exc:  # noqa: BLE001 - retry blocked sites once
        if has_curl_cffi() and _looks_blocked(exc):
            opts["impersonate"] = _impersonate_target()
            info = _extract(url, opts, download=False)
            used_impersonate = True
        else:
            raise

    if info is None:
        raise ValueError("Aucune information trouvée pour ce lien.")

    if info.get("_type") in ("playlist", "multi_video"):
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise ValueError("La playlist est vide.")
        info = entries[0]

    formats = [f for f in (info.get("formats") or []) if _is_media_format(f)]
    duration = info.get("duration")

    audio_only = [
        f for f in formats
        if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
    ]
    best_audio = max(
        audio_only,
        key=lambda f: (f.get("abr") or 0, f.get("tbr") or 0, f.get("filesize") or 0),
        default=None,
    )
    audio_size = _estimate_size(best_audio, duration) if best_audio else None

    video_formats = [
        f for f in formats
        if f.get("vcodec") not in (None, "none") and f.get("height")
    ]
    heights = sorted({int(f["height"]) for f in video_formats}, reverse=True)

    qualities: list[dict[str, Any]] = []
    for height in heights:
        candidates = [f for f in video_formats if int(f["height"]) == height]
        best = max(
            candidates,
            key=lambda f: (
                f.get("fps") or 0,
                f.get("quality") or 0,
                f.get("tbr") or 0,
                f.get("filesize") or 0,
            ),
        )
        video_size = _estimate_size(best, duration)
        total_size = None
        if video_size:
            total_size = video_size + (audio_size or 0)
        qualities.append({
            "height": height,
            "label": f"{height}p",
            "badge": HEIGHT_LABELS.get(height, ""),
            "fps": best.get("fps"),
            "codec": (best.get("vcodec") or "").split(".")[0],
            "size": total_size,
        })

    return {
        "id": info.get("id"),
        "title": info.get("title") or "Vidéo sans titre",
        "uploader": info.get("uploader") or info.get("channel") or "",
        "channel_url": info.get("channel_url") or info.get("uploader_url") or "",
        "duration": duration,
        "view_count": info.get("view_count"),
        "like_count": info.get("like_count"),
        "upload_date": info.get("upload_date"),
        "thumbnail": info.get("thumbnail") or "",
        "webpage_url": info.get("webpage_url") or url,
        "extractor": info.get("extractor_key") or info.get("extractor") or "",
        "impersonate": used_impersonate,
        "is_live": bool(info.get("is_live")),
        "description": (info.get("description") or "")[:400],
        "qualities": qualities,
        "audio": {
            "bitrate": best_audio.get("abr") if best_audio else None,
            "codec": (best_audio.get("acodec") or "").split(".")[0] if best_audio else "",
            "size": audio_size,
        },
        "has_audio": best_audio is not None,
    }


def _format_selector(kind: str, quality: str, container: str) -> str:
    if kind == "audio":
        return "bestaudio[ext=m4a]/bestaudio/best"

    height = f"[height<={int(quality)}]" if quality not in ("best", "", None) else ""

    if container == "mp4":
        # Prefer H.264 + AAC so the result plays everywhere. When no MP4 video
        # exists at that resolution (YouTube caps AVC at 1080p), take the best
        # stream and let ffmpeg mux it into MP4 instead of silently dropping to
        # a low-resolution progressive file.
        return (
            f"bv*[ext=mp4]{height}+ba[ext=m4a]/"
            f"bv*{height}+ba[ext=m4a]/"
            f"bv*{height}+ba/"
            f"b[ext=mp4]{height}/"
            f"b{height}/best"
        )
    return f"bv*{height}+ba/b{height}/best"


def _sanitize_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:180] or "video"


@dataclass
class Task:
    id: str
    url: str
    kind: str = "video"
    quality: str = "best"
    container: str = "mp4"
    audio_format: str = "mp3"
    artist: str = ""
    album: str = ""
    cover_url: str = ""
    source: str = ""
    browser: str = ""
    proxy: str = ""
    impersonate: bool = False
    status: str = "queued"          # queued | downloading | processing | completed | error | cancelled
    title: str = ""
    thumbnail: str = ""
    stage: str = ""
    progress: float = 0.0
    speed: float | None = None
    eta: int | None = None
    downloaded: int = 0
    total: int = 0
    filename: str = ""
    filepath: str = ""
    filesize: int = 0
    error: str = ""
    created: float = field(default_factory=time.time)
    finished: float | None = None
    cancel: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "url": self.url,
            "kind": self.kind,
            "quality": self.quality,
            "container": self.container,
            "audio_format": self.audio_format,
            "artist": self.artist,
            "album": self.album,
            "cover_url": self.cover_url,
            "source": self.source,
            "status": self.status,
            "title": self.title,
            "thumbnail": self.thumbnail,
            "stage": self.stage,
            "progress": round(self.progress, 2),
            "speed": self.speed,
            "eta": self.eta,
            "downloaded": self.downloaded,
            "total": self.total,
            "filename": self.filename,
            "filesize": self.filesize,
            "error": self.error,
            "created": self.created,
            "finished": self.finished,
        }


class DownloadManager:
    """Runs downloads on a small thread pool and exposes their live state."""

    def __init__(self, max_workers: int = 2) -> None:
        self._tasks: dict[str, Task] = {}
        self._lock = threading.RLock()
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ytdl")
        self._ffmpeg = FFMPEG_LOCATION

    # ---------------------------------------------------------------- helpers
    @property
    def ffmpeg(self) -> str | None:
        return self._ffmpeg

    def get(self, task_id: str) -> Task | None:
        with self._lock:
            return self._tasks.get(task_id)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            tasks = sorted(self._tasks.values(), key=lambda t: t.created, reverse=True)
        return [t.public() for t in tasks]

    # ---------------------------------------------------------------- actions
    def start(self, url: str, kind: str, quality: str, container: str, audio_format: str,
              title: str = "", thumbnail: str = "", browser: str = "",
              proxy: str = "", impersonate: bool = False, artist: str = "",
              album: str = "", cover_url: str = "", source: str = "") -> Task:
        quality_value = str(quality or "best")
        if quality_value != "best" and not quality_value.isdigit():
            quality_value = "best"

        browser_value = str(browser or "").strip().lower()
        if browser_value not in BROWSERS:
            browser_value = ""

        kind_value = kind if kind in ("audio", "music") else "video"
        format_value = str(audio_format or "mp3").lower()
        if kind_value == "music":
            if format_value not in MUSIC_FORMATS:
                format_value = "mp3"
        else:
            format_value = "m4a" if format_value == "m4a" else "mp3"

        task = Task(
            id=uuid.uuid4().hex[:12],
            url=url,
            kind=kind_value,
            quality=quality_value,
            container="mkv" if container == "mkv" else "mp4",
            audio_format=format_value,
            artist=str(artist or "").strip(),
            album=str(album or "").strip(),
            cover_url=str(cover_url or "").strip(),
            source=str(source or "").strip(),
            browser=browser_value,
            proxy=str(proxy or "").strip(),
            impersonate=bool(impersonate),
            title=title,
            thumbnail=thumbnail,
        )
        with self._lock:
            self._tasks[task.id] = task
        self._pool.submit(self._run, task)
        return task

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task.status in ("completed", "error", "cancelled"):
                return False
            task.cancel = True
            if task.status == "queued":
                task.status = "cancelled"
                task.finished = time.time()
            return True

    def remove(self, task_id: str, delete_file: bool = False) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task.status in ("downloading", "processing", "queued"):
                return False
            self._tasks.pop(task_id, None)
        if delete_file and task.filepath:
            try:
                os.remove(task.filepath)
            except OSError:
                pass
        return True

    # ------------------------------------------------------------- execution
    def _make_hook(self, task: Task):
        def hook(data: dict[str, Any]) -> None:
            if task.cancel:
                raise DownloadCancelled()

            if data.get("status") == "downloading":
                total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
                downloaded = data.get("downloaded_bytes") or 0
                if total:
                    progress = min(downloaded / total * 100, 99.9)
                else:
                    frag_index = data.get("fragment_index")
                    frag_count = data.get("fragment_count")
                    progress = (frag_index / frag_count * 100) if frag_index and frag_count else 0
                task.status = "downloading"
                task.stage = "Téléchargement"
                task.progress = progress
                task.downloaded = downloaded
                task.total = total
                task.speed = data.get("speed")
                task.eta = data.get("eta")
                if data.get("filename") and not task.filepath:
                    task.filepath = data["filename"]
                if data.get("info_dict", {}).get("title") and not task.title:
                    task.title = data["info_dict"]["title"]

            elif data.get("status") == "finished":
                task.progress = 99.9
                task.stage = "Finalisation"
                if data.get("filename"):
                    task.filepath = data["filename"]
                if data.get("info_dict", {}).get("title") and not task.title:
                    task.title = data["info_dict"]["title"]

        return hook

    def _make_pp_hook(self, task: Task):
        def hook(data: dict[str, Any]) -> None:
            if task.cancel:
                raise DownloadCancelled()
            name = data.get("postprocessor", "")
            if data.get("status") == "started":
                task.status = "processing"
                if "Merge" in name:
                    task.stage = "Fusion vidéo + audio"
                elif "ExtractAudio" in name or "Audio" in name:
                    task.stage = "Conversion audio"
                elif "Metadata" in name:
                    task.stage = "Métadonnées"
                elif "MoveFiles" in name:
                    task.stage = "Finalisation"
                else:
                    task.stage = "Post-traitement"
        return hook

    def _build_opts(self, task: Task) -> dict[str, Any]:
        selector = "bestaudio/best" if task.kind == "music" else _format_selector(task.kind, task.quality, task.container)
        outtmpl = os.path.join(DOWNLOAD_DIR, "%(title).150B [%(id)s].%(ext)s")

        opts: dict[str, Any] = {
            **_common_opts(task.browser, task.proxy, task.impersonate),
            "format": selector,
            "outtmpl": outtmpl,
            "noprogress": True,
            "concurrent_fragment_downloads": 4,
            "retries": 5,
            "fragment_retries": 5,
            "windowsfilenames": True,
            "progress_hooks": [self._make_hook(task)],
            "postprocessor_hooks": [self._make_pp_hook(task)],
        }

        if self._ffmpeg:
            opts["ffmpeg_location"] = self._ffmpeg

        if task.kind == "music":
            if task.audio_format == "ogg":
                # The bundled ffmpeg may lack libvorbis: we convert ourselves.
                opts["postprocessors"] = []
            else:
                codec, quality = MUSIC_FORMATS.get(task.audio_format, MUSIC_FORMATS["mp3"])
                opts["postprocessors"] = [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": codec,
                    "preferredquality": quality,
                }]
        elif task.kind == "audio":
            codec = task.audio_format
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": codec,
                "preferredquality": "320" if codec == "mp3" else "0",
            }]
        else:
            opts["merge_output_format"] = task.container

        return opts

    def _resolve_output(self, info: dict[str, Any] | None, task: Task) -> str | None:
        """Find the final media file on disk after yt-dlp finished."""
        if info:
            for requested in info.get("requested_downloads") or []:
                path = requested.get("filepath") or requested.get("_filename")
                if path and os.path.isfile(path):
                    return path
            if info.get("filepath") and os.path.isfile(info["filepath"]):
                return info["filepath"]

            video_id = info.get("id")
            if video_id:
                marker = f"[{video_id}]"
                matches = []
                for name in os.listdir(DOWNLOAD_DIR):
                    if marker in name and os.path.splitext(name)[1].lower() in MEDIA_EXTENSIONS:
                        matches.append(os.path.join(DOWNLOAD_DIR, name))
                if matches:
                    return max(matches, key=os.path.getmtime)

        if task.filepath and os.path.isfile(task.filepath):
            return task.filepath

        return None

    def _cleanup_partials(self, task: Task) -> None:
        """Remove this task's leftovers without touching other downloads."""
        base = task.filepath
        if not base:
            return

        candidates = set()
        candidates.update(glob.glob(base + ".part*"))
        candidates.update(glob.glob(base + ".ytdl"))
        candidates.update(glob.glob(base + ".temp*"))

        stem = os.path.splitext(base)[0]
        for path in glob.glob(stem + ".f*"):
            ext = os.path.splitext(path)[1].lower()
            if ext in MEDIA_EXTENSIONS or path.endswith(".part"):
                candidates.add(path)

        if os.path.isfile(base):
            candidates.add(base)

        for path in candidates:
            try:
                os.remove(path)
            except OSError:
                pass

    @staticmethod
    def _unique_path(path: str) -> str:
        if not os.path.exists(path):
            return path
        stem, ext = os.path.splitext(path)
        for index in range(2, 1000):
            candidate = f"{stem} ({index}){ext}"
            if not os.path.exists(candidate):
                return candidate
        return path

    def _convert_ogg(self, path: str) -> str:
        """Convert to Ogg Vorbis (fallback Opus) with our own ffmpeg build."""
        if not self._ffmpeg:
            return path
        ffmpeg = os.path.join(self._ffmpeg, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        attempts = (
            (".ogg", ["-c:a", "vorbis", "-strict", "-2", "-q:a", "5"]),
            (".opus", ["-c:a", "opus", "-strict", "-2", "-b:a", "160k"]),
        )
        for ext, codec in attempts:
            out = os.path.splitext(path)[0] + ext
            result = subprocess.run(
                [ffmpeg, "-y", "-i", path, "-vn", *codec, out],
                capture_output=True,
            )
            if result.returncode == 0 and os.path.isfile(out):
                if os.path.abspath(out) != os.path.abspath(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                return out
        return path

    @staticmethod
    def _fetch_cover(url: str) -> bytes | None:
        url = str(url or "").strip()
        if not url.startswith(("http://", "https://")):
            return None
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "TubeGrab-Music/1.0"})
            with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - user supplied media URL
                data = response.read(8 * 1024 * 1024)
            return data if len(data) >= 32 else None
        except Exception:  # noqa: BLE001 - the cover is optional
            return None

    def _tag_music(self, path: str, task: Task, info: dict[str, Any] | None) -> str:
        """Embed tags + cover and rename the file to ``Artist - Title``."""
        if metadata is None:
            raise RuntimeError("mutagen est requis : python -m pip install mutagen")

        info = info or {}
        title = task.title or str(info.get("track") or info.get("title") or "")
        artist = task.artist or str(info.get("artist") or info.get("creator") or "")
        album = task.album or str(info.get("album") or "")

        # Complete the tags with an online lookup (album, year, genre, track…).
        extra: dict[str, Any] = {}
        try:
            extra = enrich.lookup(artist, title, album)
        except Exception:  # noqa: BLE001 - enrichment is optional
            extra = {}

        fields: dict[str, Any] = {"title": title, "artist": artist, "album": album}
        for key in ("album", "albumartist", "year", "genre", "track", "disc"):
            if extra.get(key) and not fields.get(key):
                fields[key] = extra[key]

        # Prefer the official album art over the video thumbnail.
        cover = self._fetch_cover(str(extra.get("cover_url") or ""))
        if not cover:
            cover = self._fetch_cover(task.cover_url or task.thumbnail)
        encoded = base64.b64encode(cover).decode("ascii") if cover else None
        metadata.write_metadata(path, fields, encoded)

        stem = " - ".join(part for part in (artist, title) if part).strip()
        if stem:
            ext = os.path.splitext(path)[1]
            target = self._unique_path(
                os.path.join(DOWNLOAD_DIR, _sanitize_filename(stem)[:120] + ext)
            )
            if os.path.abspath(target) != os.path.abspath(path):
                try:
                    os.replace(path, target)
                    return target
                except OSError:
                    pass
        return path

    def _run(self, task: Task) -> None:
        if task.cancel:
            task.status = "cancelled"
            task.finished = time.time()
            return

        task.status = "downloading"
        task.stage = "Préparation"
        task.progress = 0.0

        try:
            opts = self._build_opts(task)
            info = _extract(task.url, opts, download=True)

            path = self._resolve_output(info, task)
            if not path or not os.path.isfile(path):
                raise RuntimeError("Le fichier téléchargé est introuvable.")

            task.filepath = path
            task.filename = os.path.basename(path)
            task.filesize = os.path.getsize(path)
            if info and info.get("title") and not task.title:
                task.title = info["title"]

            if task.kind == "music":
                if task.audio_format == "ogg":
                    path = self._convert_ogg(path)
                path = self._tag_music(path, task, info)
                task.filepath = path
                task.filename = os.path.basename(path)
                task.filesize = os.path.getsize(path)

            task.progress = 100.0
            task.stage = "Terminé"
            task.status = "completed"
            task.speed = None
            task.eta = None
            task.finished = time.time()

        except DownloadCancelled:
            self._cleanup_partials(task)
            task.status = "cancelled"
            task.stage = "Annulé"
            task.finished = time.time()

        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            self._cleanup_partials(task)
            message = str(exc).strip() or exc.__class__.__name__
            message = re.sub(r"\x1b\[[0-9;]*m", "", message)
            task.error = message[:600]
            task.status = "error"
            task.stage = "Erreur"
            task.finished = time.time()


def health() -> dict[str, Any]:
    return {
        "yt_dlp": getattr(yt_dlp.version, "__version__", "unknown"),
        "ffmpeg": bool(FFMPEG_LOCATION),
        "ffmpeg_path": FFMPEG_LOCATION or "",
        "mutagen": metadata is not None,
        "download_dir": DOWNLOAD_DIR,
        "curl_cffi": has_curl_cffi(),
        "cookies_file": find_cookies_file() or "",
        "browsers": list(BROWSERS),
    }


def validate_url(raw: str) -> str:
    """Validate and normalize a user supplied URL."""
    url = (raw or "").strip()
    if not url:
        raise ValueError("Lien manquant.")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Lien invalide.")
    if parsed.hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        raise ValueError("Lien invalide.")
    if re.match(r"^(10\.|127\.|169\.254\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)", parsed.hostname):
        raise ValueError("Lien invalide.")
    return url
