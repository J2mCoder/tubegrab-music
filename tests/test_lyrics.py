"""Lyrics (paroles) tests: tag round trips and online lookup logic.

Run:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import enrich  # noqa: E402
import metadata  # noqa: E402

BIN_FFMPEG = os.path.join(
    ROOT, "bin", "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
)
FFMPEG = BIN_FFMPEG if os.path.isfile(BIN_FFMPEG) else shutil.which("ffmpeg")

# 1x1 transparent PNG.
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)

LYRICS = "Couplet 1\nLigne deux\n\nRefrain [x2]\nFin"
SYNCED = "[ar:Test]\n[00:01.00]Hello\n[00:02.50]World"


def make_audio(path: str, ext: str) -> bool:
    if not FFMPEG:
        return False
    codecs = {
        ".mp3": ["-c:a", "libmp3lame", "-b:a", "64k"],
        ".m4a": ["-c:a", "aac", "-b:a", "64k"],
        ".flac": ["-c:a", "flac"],
    }
    result = subprocess.run(
        [
            FFMPEG, "-y", "-f", "lavfi", "-i",
            "sine=frequency=440:duration=0.4", *codecs[ext], path,
        ],
        capture_output=True,
        timeout=60,
    )
    return result.returncode == 0 and os.path.isfile(path)


class LyricsTagTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="tubegrab_lyrics_")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _roundtrip(self, ext: str) -> None:
        path = os.path.join(self.tmp, "song" + ext)
        if not make_audio(path, ext):
            self.skipTest(f"ffmpeg/codec indisponible pour {ext}")
        fields = {
            "title": "Titre test",
            "artist": "Artiste test",
            "album": "Album test",
            "albumartist": "Artiste album",
            "track": "2/10",
            "disc": "1/2",
            "year": "2024",
            "genre": "Pop",
            "comment": "Commentaire",
            "composer": "Compositeur",
            "lyrics": LYRICS,
        }
        cover = base64.b64encode(PNG_BYTES).decode("ascii")
        metadata.write_metadata(path, fields, cover)

        data = metadata.read_metadata(path)
        self.assertEqual(data["lyrics"], LYRICS)
        self.assertEqual(data["title"], "Titre test")
        self.assertEqual(data["artist"], "Artiste test")
        self.assertEqual(data["album"], "Album test")
        self.assertEqual(data["comment"], "Commentaire")
        self.assertIsNotNone(data["cover"])
        self.assertEqual(base64.b64decode(data["cover"]["base64"]), PNG_BYTES)

        # Editing lyrics preserves the existing cover when cover_base64 is None.
        metadata.write_metadata(path, {**fields, "lyrics": SYNCED}, None)
        data = metadata.read_metadata(path)
        self.assertEqual(data["lyrics"], SYNCED)
        self.assertIsNotNone(data["cover"])

        # An empty string removes the lyrics without touching other tags.
        metadata.write_metadata(path, {**fields, "lyrics": ""}, None)
        data = metadata.read_metadata(path)
        self.assertEqual(data["lyrics"], "")
        self.assertEqual(data["title"], "Titre test")
        self.assertIsNotNone(data["cover"])

    def test_mp3_lyrics_uslt(self) -> None:
        self._roundtrip(".mp3")

    def test_m4a_lyrics_atom(self) -> None:
        self._roundtrip(".m4a")

    def test_flac_lyrics_vorbis(self) -> None:
        self._roundtrip(".flac")

    def test_lyrics_newlines_are_normalized(self) -> None:
        cleaned = metadata._clean({"lyrics": "  A\r\nB\rC  "})
        self.assertEqual(cleaned["lyrics"], "A\nB\nC")


class LookupLyricsTests(unittest.TestCase):
    ITEMS = [
        {
            "trackName": "Autre chanson",
            "artistName": "Autre artiste",
            "albumName": "X",
            "duration": 100,
            "instrumental": False,
            "plainLyrics": "Mauvais texte",
            "syncedLyrics": "",
        },
        {
            "trackName": "Sans toi",
            "artistName": "Tiakola",
            "albumName": "La Nocturne",
            "duration": 211,
            "instrumental": False,
            "plainLyrics": "Paroles justes",
            "syncedLyrics": "[00:00.87] Paroles justes",
        },
        {
            "trackName": "Sans toi",
            "artistName": "Inconnu",
            "albumName": "",
            "duration": 500,
            "instrumental": False,
            "plainLyrics": "Autre version",
            "syncedLyrics": "",
        },
    ]

    def test_best_match_returns_plain_and_synced(self) -> None:
        with mock.patch.object(enrich, "_fetch_json", return_value=self.ITEMS):
            found = enrich.lookup_lyrics("Tiakola", "Sans toi", "La Nocturne", 211)
        self.assertEqual(found["source"], "LRCLIB")
        self.assertFalse(found["instrumental"])
        self.assertEqual(found["lyrics"], "Paroles justes")
        self.assertEqual(found["synced_lyrics"], "[00:00.87] Paroles justes")

    def test_no_match_returns_empty(self) -> None:
        with mock.patch.object(enrich, "_fetch_json", return_value=[]):
            self.assertEqual(enrich.lookup_lyrics("Artiste", "Titre inconnu"), {})

    def test_instrumental_is_flagged(self) -> None:
        items = [{
            "trackName": "Symphonie",
            "artistName": "Orchestre",
            "albumName": "Album",
            "duration": 120,
            "instrumental": True,
            "plainLyrics": None,
            "syncedLyrics": None,
        }]
        with mock.patch.object(enrich, "_fetch_json", return_value=items):
            found = enrich.lookup_lyrics("Orchestre", "Symphonie")
        self.assertTrue(found["instrumental"])
        self.assertEqual(found["lyrics"], "")

    def test_network_failure_raises_clear_error(self) -> None:
        with mock.patch.object(enrich, "_fetch_json", side_effect=OSError("offline")):
            with self.assertRaises(ValueError) as ctx:
                enrich.lookup_lyrics("Artiste", "Titre")
        self.assertIn("injoignable", str(ctx.exception))

    def test_lrc_to_plain_strips_timestamps(self) -> None:
        self.assertEqual(
            enrich.lrc_to_plain("[ar:Artiste]\n[00:01.50]Hello <00:02.00>world\n[00:03.00]"),
            "Hello world",
        )

    def test_clean_youtube_noise_and_split_artist_title(self) -> None:
        self.assertEqual(enrich._clean_title("Nazali (Clip Officiel)"), "Nazali")
        self.assertEqual(enrich._clean_title("Sans toi (Paroles/Lyrics)"), "Sans toi")
        self.assertEqual(enrich._clean_title("TAYC - LE TEMPS (CLIP OFFICIEL)"), "TAYC - LE TEMPS")
        self.assertEqual(enrich._clean_title("Grand bain (feat. Ninho)"), "Grand bain")
        self.assertEqual(enrich._clean_title("Eau (Remix)"), "Eau (Remix)")
        self.assertEqual(enrich._clean_artist("Tayc - Topic"), "Tayc")
        self.assertEqual(enrich._clean_artist("Dadju & Tayc"), "Dadju")
        inputs = enrich._lyrics_inputs("Tayc", "TAYC - LE TEMPS (CLIP OFFICIEL)")
        self.assertEqual((inputs["artist"], inputs["title"]), ("Tayc", "LE TEMPS"))
        inputs = enrich._lyrics_inputs("", "Tayc - Le temps")
        self.assertEqual((inputs["artist"], inputs["title"]), ("Tayc", "Le temps"))

    def test_album_is_not_sent_as_strict_filter(self) -> None:
        calls = []

        def fake_fetch(url: str):
            calls.append(url)
            return [{
                "trackName": "Jefe",
                "artistName": "Ninho",
                "albumName": "Jefe",
                "duration": 179,
                "instrumental": False,
                "plainLyrics": "Paroles",
                "syncedLyrics": "",
            }]

        with mock.patch.object(enrich, "_fetch_json", side_effect=fake_fetch):
            found = enrich.lookup_lyrics("Ninho", "Jefe (Clip Officiel)", "Destin", 180)
        self.assertEqual(found["lyrics"], "Paroles")
        self.assertIn("track_name=Jefe", calls[0])
        self.assertNotIn("album_name", calls[0])
        self.assertNotIn("Clip", calls[0])

    def test_messy_youtube_title_finds_lyrics(self) -> None:
        def fake_fetch(url: str):
            if "track_name=Nazali" in url and "artist_name=Gally" in url:
                return [{
                    "trackName": "Nazali",
                    "artistName": "Gally Garvey",
                    "albumName": "Nazali",
                    "duration": 238,
                    "instrumental": False,
                    "plainLyrics": "Paroles de Nazali",
                    "syncedLyrics": "[00:01.00]Paroles de Nazali",
                }]
            return []

        with mock.patch.object(enrich, "_fetch_json", side_effect=fake_fetch):
            found = enrich.lookup_lyrics("Gally", "Nazali (Clip Officiel)")
        self.assertEqual(found["source"], "LRCLIB")
        self.assertEqual(found["lyrics"], "Paroles de Nazali")
        self.assertTrue(found["synced_lyrics"])

    def test_same_title_other_artist_is_rejected(self) -> None:
        items = [{
            "trackName": "Meilleur homme",
            "artistName": "Lino, Yseult",
            "albumName": "",
            "duration": 200,
            "instrumental": False,
            "plainLyrics": "Mauvaises paroles",
            "syncedLyrics": "",
        }]
        with mock.patch.object(enrich, "_fetch_json", return_value=items):
            self.assertEqual(enrich.lookup_lyrics("Tayc", "Meilleur homme"), {})


if __name__ == "__main__":
    unittest.main()
