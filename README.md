# TubeGrab Music

Téléchargeur vidéo et musical local avec interface web, éditeur de métadonnées
et recherche multi-sources. Propulsé par [yt-dlp](https://github.com/yt-dlp/yt-dlp),
ffmpeg et [mutagen](https://mutagen.readthedocs.io).

- **Vidéo** : jusqu'à 8K, AV1, VP9, HDR, fusion automatique vidéo + audio.
- **Musique** : recherche YouTube / Internet Archive / Jamendo, téléchargement
  en MP3 320, M4A, FLAC ou OGG, pochette et tags intégrés.
- **Métadonnées** : édition des tags, de la pochette et des paroles pour MP3,
  M4A, FLAC, OGG et Opus (ID3, MP4, Vorbis comments). Les paroles sont
  enregistrées en USLT (MP3), `©lyr` (M4A/MP4) ou `LYRICS` (FLAC/OGG/Opus),
  en texte simple ou synchronisé (LRC).
- **Paroles** : saisie manuelle, import `.txt` / `.lrc` et recherche en ligne
  via LRCLIB (paroles simples et synchronisées, repli Lyrics.ovh) avec aperçu
  avant application, y compris par chanson dans l'édition d'album.
- **Enrichissement automatique** : album, artiste, année, genre, piste, disque
  et pochette officielle récupérés via l'API iTunes Search (repli Deezer), avec
  option de récupération des paroles.
- Progression en direct, annulation, historique, aperçu intégré.
- 100 % local : seules les requêtes de recherche / téléchargement sortent.

## Démarrage rapide (Windows)

Double-cliquez sur le raccourci **TubeGrab Music** du Bureau (ou sur
`start.bat`). Le script installe les dépendances si nécessaire, lance le
serveur et ouvre `http://127.0.0.1:8765`.

Ou manuellement :

```powershell
python -m pip install -r requirements.txt
python server.py
```

`bin/ffmpeg.exe` est fourni : fusion vidéo + audio, conversion MP3/FLAC et
conversion OGG fonctionnent immédiatement. S'il manque, lancez
`powershell -ExecutionPolicy Bypass -File setup.ps1`.

## Utilisation

1. **Vidéo** : collez un lien YouTube, TikTok, X, Instagram… puis Analysez.
2. **Musique** : tapez un titre, choisissez la source et le format, puis
   téléchargez. Les tags et la pochette sont écrits automatiquement.
3. **Métadonnées** : déposez une chanson ou tout un album. La pochette et les
   métadonnées communes (album, année, genre…) s'appliquent à toutes les
   pistes ; seul le titre, la collaboration (feat.) et le numéro de piste se
   règlent par chanson. Les infos et la pochette peuvent aussi être cherchées
   en ligne séparément (iTunes Search / Deezer / LRCLIB), et l'image déjà
   intégrée au fichier peut être extraite. Les paroles peuvent être saisies,
   collées, importées (`.txt` / `.lrc`) ou recherchées en ligne puis
   appliquées après aperçu ; en mode album, un champ commun et des paroles
   par chanson sont disponibles. Enregistrez puis téléchargez le fichier, ou
   tout l'album en `.zip`.

Les fichiers téléchargés sont enregistrés dans `downloads/`. Les fichiers
importés dans l'éditeur sont temporaires (`uploads/`, nettoyés après 24 h).

## Configuration

Variables d'environnement optionnelles :

| Variable | Défaut | Rôle |
| --- | --- | --- |
| `PORT` | `8765` | Port du serveur (essaie les suivants si occupé) |
| `HOST` | `127.0.0.1` | Interface d'écoute |
| `DOWNLOAD_DIR` | `./downloads` | Dossier de destination |
| `FFMPEG_DIR` | `./bin` | Dossier contenant `ffmpeg.exe` |
| `JAMENDO_CLIENT_ID` | — | Clé API Jamendo (source désactivée sans elle) |
| `NO_BROWSER` | — | `1` pour ne pas ouvrir le navigateur |

## Notes

- **Jamendo** nécessite une clé gratuite : créez un compte sur
  [devportal.jamendo.com](https://devportal.jamendo.com) et définissez
  `JAMENDO_CLIENT_ID`.
- Le ffmpeg fourni n'a pas `libvorbis` : le format OGG est converti par l'app
  (Vorbis natif, repli Opus). Les fichiers `.ogg` / `.opus` restent éditables.
- YouTube limite parfois les formats > 1080p sans jeton PO ; yt-dlp gère cela
  automatiquement quand c'est possible.
- Pour les vidéos privées ou connectées, utilisez un `cookies.txt` (déposé dans
  le dossier de l'app) ou l'option cookies navigateur. Fermez le navigateur
  avant, sinon yt-dlp ne peut pas lire sa base de cookies.
- Mettez yt-dlp à jour régulièrement : `python -m pip install -U yt-dlp`.

## Structure

```
server.py        serveur HTTP (bibliothèque standard)
downloader.py    intégration yt-dlp, tâches, tags et progression
metadata.py      lecture/écriture des tags, pochettes et paroles
enrich.py        recherche de métadonnées (iTunes / Deezer) et paroles (LRCLIB / Lyrics.ovh)
sources.py       recherche musicale (YouTube, Internet Archive, Jamendo)
static/          interface (HTML, CSS, JS)
tests/           tests unitaires des paroles (python -m unittest discover -s tests)
downloads/       fichiers téléchargés
uploads/         fichiers importés temporaires
bin/             ffmpeg / ffprobe
```
