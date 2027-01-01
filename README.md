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

Production and CI install `requirements.lock`, which pins the tested dependency
versions. Regenerate it deliberately when upgrading dependencies, and validate
the resulting environment on Python 3.12/Linux as well as local development.

Daily publishing records each video's intent and YouTube ID in
`queue/publishing/`. Retries finish an interrupted episode before selecting a new
script. See [recovery and deployment details](AUTOMATION.md#publishing-recovery).

Production pipeline commands render and upload publicly by default. Use `--help`
to inspect options before running them. Media providers and generation services
use the same environment variables as the GitHub workflows.

## Sleep documentary visuals

Approved on 2026-12-15 as the default for future long documentaries and sleep
compilations: archival mixed media with minimal text animation. Reference style:
`archive-mixed-media-v2` (40-second preview reviewed by the channel owner).

Both long documentaries and sleep compilations use `rendering/sleep.py`. Each
narrated part uses a fresh source at most every 16 seconds, without
looping the montage. The visual plan allocates 80% of narration time to footage
and 20% to archive imagery. Footage runs forward at 30 fps. Sources shorter than
their planned shot are skipped; missing footage stops production rather than
substituting photos. Archive images and charts stay stationary and fit completely
inside the frame, with a separate source caption when metadata is available.
Parallax is disabled for documentary sources; any future use must be restricted
to explicitly identified illustrations.

### The Last Light

The January series uses a separate, source-linked draft and preview workflow.
[The episode audit](THE_LAST_LIGHT_2027_01_AUDIT.md) lists the approved briefs,
research and archive leads. Draft The Last Light checkpoints each scene and
exports the completed script as an artifact. Preview The Last Light accepts that
run ID and episode number and renders the long video, Shorts and source records
without YouTube credentials. For a local copy, run
`python run_long_pipeline.py --review-episode path/to/draft.json --out output/review`.

The series uses longer observational shots of up to 120 seconds, splitting a shot
into distinct clips if the longer footage is unavailable. The time split remains
80% footage and 20% graphics or archive images. Each episode includes an original
qualitative diagram in its opening section. Archive lookups still need real clips
with attributable source and license records. A complete script artifact is a
review draft. Queue a script for the ordinary publishing workflow after checking
its rendered evidence, subtitles, credits and companion Shorts.

`python plan_last_light_media.py` builds an offline review ledger in
`output/the-last-light-footage.json`. It assigns different NOAA catalog IDs to
each episode and flags shortages. The [production copy](planning/the_last_light_2027_01_footage.json)
lets the renderer prioritize the selected episode's candidates and reserve the others
for their assigned episodes. The renderer still checks the chosen assets and provenance.

The historical source backfill recovers provider IDs and lookup URLs where the
original filenames or registry support them. Recovered Pexels URLs are API
references and do not establish individual creator credit. Recovered NASA
records need individual rights review. New long videos, Shorts and thumbnails
keep their selected source metadata with the render.

Shots use 0.25-second fades through black, preserving narration and chapter timing.
Chapter titles and the mascot appear only during the first six seconds of a chapter.
Up to two statistic captions follow their spoken sentences during the opening
three minutes; later listening/sleep sections have no statistic animations.
Old visual-style renders are invalidated on resume.

Provider IDs, filenames and SHA-256 content hashes are checked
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

Publishing commands default to private uploads and keep rendered artifacts. Use
`--dry-run` to preview a publishing command and `--privacy public` to publish
immediately. See [Automation](AUTOMATION.md) for recovery, the SQLite runtime
database and CI checks.
