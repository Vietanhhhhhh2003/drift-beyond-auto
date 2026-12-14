# Drift Beyond

Automated calm space and ocean documentaries, narrated Shorts, and YouTube publishing.

## Source layout

```text
drift_beyond/
  domain/          Pure subtitle timing and formatting rules
  application/     Content generation, duplicate checks, pipeline orchestration,
                   daily queue runner, comments and reporting
  rendering/       Documentary, sleep montage, Shorts, thumbnails and branding
  infrastructure/  FFmpeg, Edge TTS, media providers, YouTube, translation,
                   published history and artifact storage
  paths.py         Repository root independent of the working directory
tests/             Offline regression and architecture checks
queue/             Pending and completed episode JSON files
```

Application code orchestrates rendering and external adapters. Domain code must
remain independent of rendering, application code, network clients and storage.
Renderers share focused FFmpeg, speech and subtitle modules instead of importing
utilities from the documentary renderer. New implementation belongs in the package.

Root Python scripts are compatibility entry points for existing scheduled jobs,
workflow commands and imports. They forward to the package without duplicating
implementation. Existing local changes were carried into the relocated modules.
Data, credentials, branding assets and generated files remain in their existing
locations. Do not commit OAuth credentials or rendered media.

## Run

Install `requirements.txt` in a Python virtual environment, then use the existing
commands or their package equivalents:

```powershell
python run_long_pipeline.py --help
python -m drift_beyond.application.long_pipeline --help
python auto_daily.py --dry-run
python -m unittest discover -s tests -v
```

Production pipeline commands render and upload publicly by default. Use `--help`
to inspect options before running them. Media providers and generation services
use the same environment variables as the GitHub workflows.

## Sleep documentary visuals

Both long documentaries and sleep compilations use `rendering/sleep.py`. Each
narrated part now uses a fresh source approximately every 32 seconds, without
looping the montage. Provider IDs, filenames and SHA-256 content hashes are checked
against persistent history. Image difference hashes also reject resized copies.
Strict documentary renders stop if real unused sources
are exhausted. A source manifest is saved alongside the video and under
`queue/media_history/`. Source reservations survive failed renders so retries err
on the side of excluding too much rather than recycling a published source.
Lunar image searches also inspect NASA metadata to exclude public events and
unrelated planets instead of accepting every result containing "Apollo" or "Moon".

Long episode publishing checks narration and titles against all pending and archived
scripts. Sleep compilations require explicit unpublished source scripts; recycling
old episodes is disabled. ID and exact-byte checks do not establish semantic
originality or identify every transcoded copy across different providers.
