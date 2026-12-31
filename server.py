"""TubeGrab - local web server (standard library only).

Run:  python server.py
Then open http://127.0.0.1:8765
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import downloader
import enrich
import metadata
import sources

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
HOST = os.environ.get("HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("PORT", "8765"))
MAX_BODY = 1024 * 1024
MAX_UPLOAD = 512 * 1024 * 1024
MAX_METADATA_BODY = 32 * 1024 * 1024
UPLOAD_TTL = 24 * 3600

os.makedirs(UPLOAD_DIR, exist_ok=True)

manager = downloader.DownloadManager(max_workers=2)

EXTRA_TYPES = {
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mp4": "video/mp4",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".opus": "audio/ogg",
    ".svg": "image/svg+xml",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
}


def guess_type(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return EXTRA_TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


def clean_proxy(value: object) -> str:
    proxy = str(value or "").strip()
    if not proxy:
        return ""
    if not re.match(r"^(https?|socks4a?|socks5h?)://", proxy, re.IGNORECASE):
        raise ValueError("Proxy invalide : utilisez http://, https:// ou socks5://.")
    if any(char.isspace() for char in proxy):
        raise ValueError("Proxy invalide.")
    return proxy


def human_error(exc: Exception) -> str:
    message = str(exc).strip() or exc.__class__.__name__
    message = re.sub(r"\x1b\[[0-9;]*m", "", message)
    message = re.sub(r"^ERROR:\s*", "", message)
    return message[:600]


# -------------------------------------------------------------- uploaded files
def cleanup_uploads() -> None:
    """Drop uploads older than a day (they are temporary working copies)."""
    now = time.time()
    for name in os.listdir(UPLOAD_DIR):
        path = os.path.join(UPLOAD_DIR, name)
        try:
            if os.path.isfile(path) and now - os.path.getmtime(path) > UPLOAD_TTL:
                os.remove(path)
        except OSError:
            pass


def convert_webm_to_mp3(src_path: str, dst_path: str) -> bool:
    """Re-encode a WebM/Opus file (often renamed .mp3) as a real MP3."""
    ffmpeg_dir = downloader.FFMPEG_LOCATION
    if not ffmpeg_dir:
        return False
    ffmpeg = os.path.join(ffmpeg_dir, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    try:
        result = subprocess.run(
            [ffmpeg, "-y", "-i", src_path, "-vn", "-c:a", "libmp3lame", "-b:a", "192k", dst_path],
            capture_output=True,
            timeout=600,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return (
        result.returncode == 0
        and os.path.isfile(dst_path)
        and os.path.getsize(dst_path) > 0
    )


def upload_file(upload_id: str) -> str | None:
    upload_id = re.sub(r"[^0-9a-f]", "", str(upload_id or "").lower())
    if not upload_id:
        return None
    for name in os.listdir(UPLOAD_DIR):
        if name.startswith(upload_id + ".") and not name.endswith(".json"):
            return os.path.join(UPLOAD_DIR, name)
    return None


def upload_info(upload_id: str) -> dict:
    upload_id = re.sub(r"[^0-9a-f]", "", str(upload_id or "").lower())
    sidecar = os.path.join(UPLOAD_DIR, upload_id + ".json")
    try:
        with open(sidecar, encoding="utf-8") as handle:
            data = json.load(handle)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def remove_upload(upload_id: str) -> bool:
    file_path = upload_file(upload_id)
    removed = False
    if file_path:
        try:
            os.remove(file_path)
            removed = True
        except OSError:
            pass
    sidecar = os.path.join(UPLOAD_DIR, re.sub(r"[^0-9a-f]", "", str(upload_id or "").lower()) + ".json")
    try:
        os.remove(sidecar)
    except OSError:
        pass
    return removed


class Handler(BaseHTTPRequestHandler):
    server_version = "TubeGrab/1.0"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------- utilities
    def log_message(self, fmt: str, *args) -> None:  # quieter console
        if os.environ.get("TUBEGRAB_VERBOSE"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def handle_one_request(self) -> None:
        # Browsers sometimes abort keep-alive connections: not an app error.
        try:
            super().handle_one_request()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            self.close_connection = True

    def _send_json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, message: str, status: int = 400) -> None:
        self._send_json({"ok": False, "error": message}, status)

    def _read_json(self, max_body: int = MAX_BODY) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > max_body:
            raise ValueError("Requête trop volumineuse.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("JSON invalide.") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON invalide.")
        return data

    def _safe_static(self, url_path: str) -> str | None:
        rel = unquote(url_path).lstrip("/")
        full = os.path.abspath(os.path.join(STATIC_DIR, rel))
        root = os.path.abspath(STATIC_DIR) + os.sep
        if not full.startswith(root):
            return None
        return full if os.path.isfile(full) else None

    def _serve_file(self, path: str, download_name: str | None = None,
                    inline: bool = False, status: int = 200) -> None:
        if not os.path.isfile(path):
            self._send_error_json("Fichier introuvable.", 404)
            return

        file_size = os.path.getsize(path)
        ctype = guess_type(path)
        start, end = 0, file_size - 1
        partial = False

        range_header = self.headers.get("Range")
        if range_header and inline:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if match:
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = int(last) if last else file_size - 1
                elif last:
                    start = max(file_size - int(last), 0)
                if start > end or start >= file_size:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(end, file_size - 1)
                partial = True

        length = end - start + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        if download_name:
            ascii_name = re.sub(r'[^\x20-\x7e]', "_", download_name).replace('"', "")
            disposition = "inline" if inline else "attachment"
            self.send_header(
                "Content-Disposition",
                f'{disposition}; filename="{ascii_name}"; '
                f"filename*=UTF-8''{quote(download_name)}",
            )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        if self.command == "HEAD":
            return

        with open(path, "rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                remaining -= len(chunk)

    def _task_file(self, query: dict[str, list[str]]) -> tuple[downloader.Task, str] | None:
        task_id = (query.get("id") or [""])[0]
        task = manager.get(task_id)
        if not task or not task.filepath or not os.path.isfile(task.filepath):
            self._send_error_json("Fichier introuvable.", 404)
            return None
        return task, task.filepath

    # ----------------------------------------------------------------- routes
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        try:
            if path in ("/", "/index.html"):
                self._serve_file(os.path.join(STATIC_DIR, "index.html"))
                return

            if path == "/favicon.ico":
                self._serve_file(os.path.join(STATIC_DIR, "favicon.svg"))
                return

            if path.startswith("/static/"):
                full = self._safe_static(path[len("/static/"):])
                if not full:
                    self._send_error_json("Ressource introuvable.", 404)
                    return
                self._serve_file(full)
                return

            if path == "/api/health":
                self._send_json({"ok": True, **downloader.health(), **sources.health()})
                return

            if path == "/api/tasks":
                self._send_json({"ok": True, "tasks": manager.list()})
                return

            if path == "/api/file":
                found = self._task_file(query)
                if found:
                    task, file_path = found
                    self._serve_file(file_path, download_name=task.filename or os.path.basename(file_path))
                return

            if path == "/api/preview":
                found = self._task_file(query)
                if found:
                    task, file_path = found
                    self._serve_file(file_path, download_name=task.filename or os.path.basename(file_path), inline=True)
                return

            if path == "/api/uploads/zip":
                # Download a whole batch (album) as one zip of the uploaded files.
                entries = []
                for upload_id in query.get("id") or []:
                    file_path = upload_file(upload_id)
                    if file_path:
                        clean_id = re.sub(r"[^0-9a-f]", "", upload_id.lower())
                        entries.append((clean_id, file_path))
                if not entries:
                    self._send_error_json("Fichier introuvable.", 404)
                    return

                zip_path = os.path.join(UPLOAD_DIR, uuid.uuid4().hex + ".zip")
                used_names: set[str] = set()
                try:
                    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
                        for clean_id, file_path in entries:
                            name = upload_info(clean_id).get("filename") or os.path.basename(file_path)
                            name = os.path.basename(name) or os.path.basename(file_path)
                            stem, ext = os.path.splitext(name)
                            candidate, suffix = name, 2
                            while candidate in used_names:
                                candidate = f"{stem} ({suffix}){ext}"
                                suffix += 1
                            used_names.add(candidate)
                            archive.write(file_path, candidate)
                    self._serve_file(zip_path, download_name="album.zip")
                finally:
                    try:
                        os.remove(zip_path)
                    except OSError:
                        pass
                return

            if path == "/api/upload/file":
                upload_id = (query.get("id") or [""])[0]
                file_path = upload_file(upload_id)
                if not file_path:
                    self._send_error_json("Fichier introuvable.", 404)
                    return
                info = upload_info(upload_id)
                self._serve_file(file_path, download_name=info.get("filename") or os.path.basename(file_path))
                return

            self._send_error_json("Route inconnue.", 404)

        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(human_error(exc), 500)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path

        try:
            if path == "/api/info":
                data = self._read_json()
                url = downloader.validate_url(str(data.get("url", "")))
                info = downloader.get_info(
                    url,
                    browser=str(data.get("browser") or ""),
                    proxy=clean_proxy(data.get("proxy")),
                )
                self._send_json({"ok": True, "info": info})
                return

            if path == "/api/download":
                data = self._read_json()
                url = downloader.validate_url(str(data.get("url", "")))
                task = manager.start(
                    url=url,
                    kind=str(data.get("kind") or "video"),
                    quality=str(data.get("quality") or "best"),
                    container=str(data.get("container") or "mp4"),
                    audio_format=str(data.get("audio_format") or "mp3"),
                    title=str(data.get("title") or ""),
                    thumbnail=str(data.get("thumbnail") or ""),
                    browser=str(data.get("browser") or ""),
                    proxy=clean_proxy(data.get("proxy")),
                    impersonate=bool(data.get("impersonate")),
                )
                self._send_json({"ok": True, "task": task.public()})
                return

            if path == "/api/cancel":
                data = self._read_json()
                ok = manager.cancel(str(data.get("id") or ""))
                self._send_json({"ok": ok})
                return

            if path == "/api/remove":
                data = self._read_json()
                ok = manager.remove(
                    str(data.get("id") or ""),
                    delete_file=bool(data.get("delete_file")),
                )
                self._send_json({"ok": ok})
                return

            if path == "/api/reveal":
                data = self._read_json()
                task = manager.get(str(data.get("id") or ""))
                if not task or not task.filepath:
                    self._send_error_json("Fichier introuvable.", 404)
                    return
                reveal_in_folder(task.filepath)
                self._send_json({"ok": True})
                return

            if path == "/api/open-folder":
                open_folder(downloader.DOWNLOAD_DIR)
                self._send_json({"ok": True})
                return

            if path == "/api/music/search":
                data = self._read_json()
                results = sources.search(
                    str(data.get("query") or ""),
                    source=str(data.get("source") or "youtube"),
                    limit=int(data.get("limit") or 12),
                )
                self._send_json({"ok": True, "results": results})
                return

            if path == "/api/music/download":
                data = self._read_json()
                url = downloader.validate_url(str(data.get("url") or ""))
                task = manager.start(
                    url=url,
                    kind="music",
                    quality="best",
                    container="mp4",
                    audio_format=str(data.get("format") or "mp3"),
                    title=str(data.get("title") or ""),
                    thumbnail=str(data.get("thumbnail") or ""),
                    artist=str(data.get("artist") or ""),
                    album=str(data.get("album") or ""),
                    cover_url=str(data.get("cover") or data.get("thumbnail") or ""),
                    source=str(data.get("source") or ""),
                    browser=str(data.get("browser") or ""),
                    proxy=clean_proxy(data.get("proxy")),
                    impersonate=bool(data.get("impersonate")),
                )
                self._send_json({"ok": True, "task": task.public()})
                return

            if path == "/api/upload":
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    raise ValueError("Fichier vide.")
                if length > MAX_UPLOAD:
                    raise ValueError("Fichier trop volumineux (max 512 Mo).")
                raw = self.rfile.read(length)
                filename = os.path.basename(unquote(self.headers.get("X-Filename") or "audio.mp3")) or "audio.mp3"
                ext = os.path.splitext(filename)[1].lower()
                if ext not in metadata.SUPPORTED_EXTENSIONS + (".webm",):
                    raise ValueError("Format non pris en charge (MP3, M4A, FLAC, OGG, WebM).")
                upload_id = uuid.uuid4().hex
                saved_path = os.path.join(UPLOAD_DIR, upload_id + ext)
                with open(saved_path, "wb") as handle:
                    handle.write(raw)

                # Files downloaded elsewhere are often WebM/Opus renamed .mp3:
                # convert them to a real MP3 so tags and players accept them.
                converted_from = ""
                if metadata._sniff_kind(saved_path) == ".webm":
                    # Distinct temp name: ffmpeg refuses identical in/out paths.
                    tmp_mp3 = os.path.join(UPLOAD_DIR, upload_id + ".converted.mp3")
                    if convert_webm_to_mp3(saved_path, tmp_mp3):
                        os.remove(saved_path)
                        saved_path = os.path.join(UPLOAD_DIR, upload_id + ".mp3")
                        os.replace(tmp_mp3, saved_path)
                        ext = ".mp3"
                        converted_from = "webm"

                with open(os.path.join(UPLOAD_DIR, upload_id + ".json"), "w", encoding="utf-8") as handle:
                    json.dump({"filename": filename}, handle)
                self._send_json({
                    "ok": True,
                    "upload": {
                        "id": upload_id,
                        "filename": filename,
                        "size": os.path.getsize(saved_path) if os.path.isfile(saved_path) else len(raw),
                        "converted_from": converted_from,
                    },
                })
                return

            if path == "/api/upload/remove":
                data = self._read_json()
                self._send_json({"ok": remove_upload(str(data.get("id") or ""))})
                return

            if path == "/api/metadata/read":
                data = self._read_json()
                upload_id = str(data.get("id") or "")
                file_path = upload_file(upload_id)
                if not file_path:
                    self._send_error_json("Fichier introuvable.", 404)
                    return
                info = metadata.read_metadata(file_path)
                info["id"] = re.sub(r"[^0-9a-f]", "", upload_id.lower())
                self._send_json({"ok": True, "metadata": info})
                return

            if path == "/api/metadata/write":
                data = self._read_json(MAX_METADATA_BODY)
                upload_id = str(data.get("id") or "")
                file_path = upload_file(upload_id)
                if not file_path:
                    self._send_error_json("Fichier introuvable.", 404)
                    return
                fields = data.get("fields") or {}
                if not isinstance(fields, dict):
                    raise ValueError("Métadonnées invalides.")
                cover = data.get("cover_base64")
                metadata.write_metadata(file_path, fields, None if cover is None else str(cover))
                info = metadata.read_metadata(file_path)
                info["id"] = re.sub(r"[^0-9a-f]", "", upload_id.lower())
                self._send_json({"ok": True, "metadata": info})
                return

            if path == "/api/metadata/search-info":
                data = self._read_json()
                info = enrich.lookup_info(
                    str(data.get("artist") or ""),
                    str(data.get("title") or ""),
                )
                self._send_json({"ok": True, "info": info})
                return

            if path == "/api/metadata/search-lyrics":
                data = self._read_json()
                found = enrich.lookup_lyrics(
                    str(data.get("artist") or ""),
                    str(data.get("title") or ""),
                    str(data.get("album") or ""),
                    data.get("duration"),
                )
                self._send_json({"ok": True, "lyrics": found or None})
                return

            if path == "/api/metadata/search-cover":
                data = self._read_json()
                cover_url = enrich.lookup_cover(
                    str(data.get("artist") or ""),
                    str(data.get("title") or ""),
                    str(data.get("album") or ""),
                )
                cover = enrich.fetch_image(cover_url) if cover_url else None
                self._send_json({"ok": True, "cover": cover})
                return

            self._send_error_json("Route inconnue.", 404)

        except ValueError as exc:
            self._send_error_json(human_error(exc), 400)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(human_error(exc), 500)


def reveal_in_folder(path: str) -> None:
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])


def open_folder(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    if os.name == "nt":
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def port_available(port: int) -> bool:
    # SO_REUSEADDR lets Windows bind over an existing listener, so a plain
    # bind is not enough: first check that nothing answers on the port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.25)
        if probe.connect_ex((HOST, port)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, port))
            return True
        except OSError:
            return False


def main() -> None:
    cleanup_uploads()
    port = DEFAULT_PORT
    for candidate in range(DEFAULT_PORT, DEFAULT_PORT + 20):
        if port_available(candidate):
            port = candidate
            break

    httpd = ThreadingHTTPServer((HOST, port), Handler)
    httpd.daemon_threads = True

    url = f"http://{HOST}:{port}"
    status = downloader.health()

    print("")
    print("  TubeGrab Music")
    print(f"  Interface : {url}")
    print(f"  Dossier   : {status['download_dir']}")
    print(f"  yt-dlp    : {status['yt_dlp']}")
    print(f"  ffmpeg    : {status['ffmpeg_path'] or 'NON TROUVE (lancez setup.ps1)'}")
    print(f"  mutagen   : {'OK' if status['mutagen'] else 'NON TROUVE (python -m pip install mutagen)'}")
    print("")
    print("  Ctrl+C pour arrêter.")
    print("")

    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  Arrêt du serveur.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
