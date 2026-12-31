"""Music metadata: read and write tags + cover art + lyrics.

Supported formats: MP3 (ID3), M4A/MP4, FLAC and OGG/Opus (Vorbis comments).
The cover is embedded in the file itself: APIC frame for MP3, ``covr`` atom
for MP4, native pictures for FLAC and ``metadata_block_picture`` for OGG.
Lyrics use the USLT frame for MP3, the ``©lyr`` atom for M4A/MP4 and the
``LYRICS`` Vorbis comment for FLAC/OGG/Opus (plain text or synced LRC).
"""

from __future__ import annotations

import base64
import os
from typing import Any

from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    COMM,
    ID3,
    TALB,
    TCOM,
    TCON,
    TDRC,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TRCK,
    USLT,
    PictureType,
)
from mutagen.id3 import ID3NoHeaderError
from mutagen import MutagenError
from mutagen.mp3 import MP3, HeaderNotFoundError
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

SUPPORTED_EXTENSIONS = (".mp3", ".m4a", ".mp4", ".flac", ".ogg", ".opus")

# Generic field names shared by every format.
FIELDS = (
    "title", "artist", "album", "albumartist", "track",
    "disc", "year", "genre", "comment", "composer", "lyrics",
)

VORBIS_KEYS = {
    "title": "title",
    "artist": "artist",
    "album": "album",
    "albumartist": "albumartist",
    "track": "tracknumber",
    "disc": "discnumber",
    "year": "date",
    "genre": "genre",
    "comment": "comment",
    "composer": "composer",
    "lyrics": "LYRICS",
}

def _sniff_kind(path: str) -> str | None:
    """Detect the real format from magic bytes (misnamed files happen)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(64)
    except OSError:
        return None
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"  # Matroska/WebM (often an Opus file renamed .mp3)
    if head.startswith(b"fLaC"):
        return ".flac"
    if head.startswith(b"OggS"):
        return ".opus" if b"OpusHead" in head else ".ogg"
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return ".m4a"
    if head.startswith(b"ID3"):
        return ".mp3"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return ".mp3"
    return None


MP4_KEYS = {
    "title": "\xa9nam",
    "artist": "\xa9ART",
    "album": "\xa9alb",
    "albumartist": "aART",
    "year": "\xa9day",
    "genre": "\xa9gen",
    "comment": "\xa9cmt",
    "composer": "\xa9wrt",
    "lyrics": "\xa9lyr",
}


# ---------------------------------------------------------------- image helpers
def image_mime(data: bytes) -> str:
    """Guess the mime type of an embedded picture from its magic bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data.startswith(b"GIF8"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def image_size(data: bytes) -> tuple[int, int, int]:
    """Best-effort (width, height, depth) for PNG and JPEG data."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        return width, height, 24

    if data.startswith(b"\xff\xd8"):
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                height = int.from_bytes(data[index + 5:index + 7], "big")
                width = int.from_bytes(data[index + 7:index + 9], "big")
                return width, height, 24
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            length = int.from_bytes(data[index + 2:index + 4], "big")
            index += 2 + length

    return 0, 0, 0


def _cover_payload(data: bytes | None) -> dict[str, Any] | None:
    if not data:
        return None
    return {
        "mime": image_mime(data),
        "base64": base64.b64encode(data).decode("ascii"),
        "size": len(data),
    }


def _decode_cover(value: str | None) -> bytes | None:
    """Decode a base64 cover (plain or data URL). Empty string means remove."""
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return b""
    if value.startswith("data:") and "," in value:
        value = value.split(",", 1)[1]
    try:
        return base64.b64decode(value, validate=False)
    except (ValueError, TypeError) as exc:
        raise ValueError("Image de pochette invalide.") from exc


# ------------------------------------------------------------------- read tags
def _read_mp3(path: str) -> dict[str, Any]:
    length = 0.0
    try:
        audio = MP3(path)
        tags = audio.tags
        length = audio.info.length if audio.info else 0.0
    except (HeaderNotFoundError, MutagenError):
        # No valid MPEG audio frame (truncated/corrupt file): the ID3 tags
        # themselves can still be readable even without playable audio.
        try:
            tags = ID3(path)
        except ID3NoHeaderError as exc:
            raise ValueError(
                "Fichier MP3 illisible : aucune trame audio MPEG ni étiquette ID3 "
                "trouvée. Le fichier est peut-être corrompu, incomplet, ou ce n'est "
                "pas un vrai MP3 (mauvaise extension ?)."
            ) from exc
    data: dict[str, Any] = {}

    def first(frame_id: str) -> str:
        frame = tags.get(frame_id) if tags else None
        if frame is None:
            return ""
        text = getattr(frame, "text", None)
        if text:
            return str(text[0])
        return str(frame)

    data["title"] = first("TIT2")
    data["artist"] = first("TPE1")
    data["album"] = first("TALB")
    data["albumartist"] = first("TPE2")
    data["track"] = first("TRCK")
    data["disc"] = first("TPOS")
    data["year"] = first("TDRC")
    data["genre"] = first("TCON")
    data["composer"] = first("TCOM")
    comment = tags.get("COMM::eng") or tags.get("COMM:") if tags else None
    data["comment"] = str(getattr(comment, "text", [""])[0]) if comment else ""
    lyrics_frames = tags.getall("USLT") if tags else []
    data["lyrics"] = str(lyrics_frames[0].text) if lyrics_frames else ""

    cover = None
    if tags:
        pictures = tags.getall("APIC")
        if pictures:
            front = next((p for p in pictures if p.type == PictureType.COVER_FRONT), pictures[0])
            cover = bytes(front.data)
    data["cover"] = _cover_payload(cover)
    data["duration"] = length
    return data


def _read_mp4(path: str) -> dict[str, Any]:
    audio = MP4(path)
    tags = audio.tags or {}
    data: dict[str, Any] = {key: "" for key in FIELDS}

    for field, key in MP4_KEYS.items():
        value = tags.get(key)
        if value:
            data[field] = str(value[0])

    track = tags.get("trkn")
    if track:
        number, total = (list(track[0]) + [0, 0])[:2]
        data["track"] = f"{number}/{total}" if total else str(number)
    disk = tags.get("disk")
    if disk:
        number, total = (list(disk[0]) + [0, 0])[:2]
        data["disc"] = f"{number}/{total}" if total else str(number)

    cover = None
    covers = tags.get("covr")
    if covers:
        cover = bytes(covers[0])
    data["cover"] = _cover_payload(cover)
    data["duration"] = audio.info.length
    return data


def _read_vorbis(path: str, audio: Any) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for field, key in VORBIS_KEYS.items():
        data[field] = str(audio.get(key, [""])[0]) if audio.get(key) else ""

    cover = None
    if isinstance(audio, FLAC):
        if audio.pictures:
            cover = bytes(audio.pictures[0].data)
    else:
        encoded = audio.get("metadata_block_picture")
        if encoded:
            try:
                picture = Picture(base64.b64decode(encoded[0]))
                cover = bytes(picture.data)
            except (ValueError, TypeError):
                cover = None

    data["cover"] = _cover_payload(cover)
    data["duration"] = audio.info.length
    return data


def read_metadata(path: str) -> dict[str, Any]:
    """Read generic tags, cover and duration from an audio file."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Format non pris en charge : {ext or 'inconnu'}")

    # Trust the file content over the extension when it is recognizable.
    kind = _sniff_kind(path) or ext
    if kind == ".webm":
        raise ValueError(
            "Ce fichier est en réalité un WebM (audio Opus), pas un MP3 : ses "
            "métadonnées ne peuvent pas être éditées directement. L'éditeur le "
            "convertit automatiquement en MP3 à l'import (ffmpeg requis)."
        )
    try:
        if kind == ".mp3":
            data = _read_mp3(path)
        elif kind in (".m4a", ".mp4"):
            data = _read_mp4(path)
        elif kind == ".flac":
            data = _read_vorbis(path, FLAC(path))
        elif kind == ".opus":
            data = _read_vorbis(path, OggOpus(path))
        else:
            data = _read_vorbis(path, OggVorbis(path))
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - mutagen errors vary by format
        label = kind.lstrip(".").upper()
        raise ValueError(
            f"Fichier {label} illisible ou corrompu : impossible de lire ses "
            f"métadonnées ({exc})."
        ) from exc

    for field in FIELDS:
        data.setdefault(field, "")
    data["format"] = kind.lstrip(".").upper()
    data["filename"] = os.path.basename(path)
    data["size"] = os.path.getsize(path)
    return data


# ------------------------------------------------------------------ write tags
def _clean(fields: dict[str, Any]) -> dict[str, str]:
    clean = {key: str(fields.get(key) or "").strip() for key in FIELDS}
    clean["lyrics"] = clean["lyrics"].replace("\r\n", "\n").replace("\r", "\n")
    return clean


def _write_mp3(path: str, fields: dict[str, str], cover: bytes | None) -> None:
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        # No tags yet: only accept files that really contain MPEG audio.
        try:
            with open(path, "rb") as handle:
                head = handle.read(2)
        except OSError:
            head = b""
        if not (len(head) == 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
            raise ValueError(
                "Fichier MP3 illisible : aucune trame audio MPEG ni étiquette ID3 "
                "trouvée. Le fichier est peut-être corrompu, incomplet, ou ce n'est "
                "pas un vrai MP3 (mauvaise extension ?)."
            )
        tags = ID3()

    frames = {
        "TIT2": TIT2,
        "TPE1": TPE1,
        "TALB": TALB,
        "TPE2": TPE2,
        "TRCK": TRCK,
        "TPOS": TPOS,
        "TDRC": TDRC,
        "TCON": TCON,
        "TCOM": TCOM,
    }
    for frame_id, frame_class in frames.items():
        field = {
            "TIT2": "title", "TPE1": "artist", "TALB": "album", "TPE2": "albumartist",
            "TRCK": "track", "TPOS": "disc", "TDRC": "year", "TCON": "genre", "TCOM": "composer",
        }[frame_id]
        value = fields[field]
        if value:
            tags.setall(frame_id, [frame_class(encoding=3, text=[value])])
        else:
            tags.delall(frame_id)

    tags.delall("COMM")
    if fields["comment"]:
        tags.add(COMM(encoding=3, lang="eng", desc="", text=[fields["comment"]]))

    tags.delall("USLT")
    if fields["lyrics"]:
        tags.add(USLT(encoding=3, lang="eng", desc="", text=fields["lyrics"]))

    if cover is not None:
        tags.delall("APIC")
        if cover:
            tags.add(APIC(
                mime=image_mime(cover),
                type=PictureType.COVER_FRONT,
                desc="Cover",
                data=cover,
            ))

    tags.save(path, v2_version=3)


def _write_mp4(path: str, fields: dict[str, str], cover: bytes | None) -> None:
    audio = MP4(path)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags

    for field, key in MP4_KEYS.items():
        if fields[field]:
            tags[key] = [fields[field]]
        elif key in tags:
            del tags[key]

    def pair(value: str) -> list[tuple[int, int]]:
        number, _, total = value.partition("/")
        if not number.isdigit():
            return []
        return [(int(number), int(total) if total.isdigit() else 0)]

    track = pair(fields["track"])
    if track:
        tags["trkn"] = track
    elif "trkn" in tags:
        del tags["trkn"]

    disc = pair(fields["disc"])
    if disc:
        tags["disk"] = disc
    elif "disk" in tags:
        del tags["disk"]

    if cover is not None:
        if cover:
            image_format = MP4Cover.FORMAT_PNG if image_mime(cover) == "image/png" else MP4Cover.FORMAT_JPEG
            tags["covr"] = [MP4Cover(cover, imageformat=image_format)]
        elif "covr" in tags:
            del tags["covr"]

    audio.save()


def _write_flac(path: str, fields: dict[str, str], cover: bytes | None) -> None:
    audio = FLAC(path)
    for field, key in VORBIS_KEYS.items():
        audio.pop(key, None)
        if fields[field]:
            audio[key] = fields[field]

    if cover is not None:
        audio.clear_pictures()
        if cover:
            picture = Picture()
            picture.type = PictureType.COVER_FRONT
            picture.mime = image_mime(cover)
            picture.desc = "Cover"
            picture.data = cover
            picture.width, picture.height, picture.depth = image_size(cover)
            audio.add_picture(picture)

    audio.save()


def _write_vorbis(path: str, audio: Any, fields: dict[str, str], cover: bytes | None) -> None:
    for field, key in VORBIS_KEYS.items():
        audio.pop(key, None)
        if fields[field]:
            audio[key] = fields[field]

    if cover is not None:
        audio.pop("metadata_block_picture", None)
        if cover:
            picture = Picture()
            picture.type = PictureType.COVER_FRONT
            picture.mime = image_mime(cover)
            picture.desc = "Cover"
            picture.data = cover
            picture.width, picture.height, picture.depth = image_size(cover)
            audio["metadata_block_picture"] = [
                base64.b64encode(picture.write()).decode("ascii")
            ]

    audio.save()


def write_metadata(path: str, fields: dict[str, Any], cover_base64: str | None = None) -> None:
    """Write tags (and optionally the cover) into an audio file.

    ``cover_base64``: ``None`` leaves the existing cover untouched, an empty
    string removes it, anything else replaces it (plain base64 or data URL).
    """
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Format non pris en charge : {ext or 'inconnu'}")

    clean = _clean(fields)
    cover = _decode_cover(cover_base64)
    kind = _sniff_kind(path) or ext
    if kind == ".webm":
        raise ValueError(
            "Ce fichier est en réalité un WebM (audio Opus), pas un MP3 : ses "
            "métadonnées ne peuvent pas être éditées directement. L'éditeur le "
            "convertit automatiquement en MP3 à l'import (ffmpeg requis)."
        )

    try:
        if kind == ".mp3":
            _write_mp3(path, clean, cover)
        elif kind in (".m4a", ".mp4"):
            _write_mp4(path, clean, cover)
        elif kind == ".flac":
            _write_flac(path, clean, cover)
        elif kind == ".opus":
            _write_vorbis(path, OggOpus(path), clean, cover)
        else:
            _write_vorbis(path, OggVorbis(path), clean, cover)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - mutagen errors vary by format
        label = kind.lstrip(".").upper()
        raise ValueError(
            f"Fichier {label} illisible ou corrompu : impossible d'y écrire "
            f"les métadonnées ({exc})."
        ) from exc
