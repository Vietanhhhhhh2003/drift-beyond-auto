# Cloud scheduling

The daily workflow runs on GitHub's `ubuntu-latest` runners. The owner's PC can
remain powered off. GitHub triggers it at 05:07 and 06:37 Vietnam time, with
additional retry opportunities at 09:17 and 12:17 (UTC+7). GitHub can delay or drop
scheduled triggers; these times are targets, not an exact-time guarantee.

All triggers share the publishing concurrency group and check YouTube before
rendering to avoid another long upload on the same Vietnam calendar day. Wednesday
and Saturday remain rest days for long uploads. A workflow success can mean an
upload was skipped; inspect the pipeline step to confirm an actual publication.

Run `./register_windows_schedule.ps1` to disable the old Windows dispatch task.
It used `StartWhenAvailable`, which dispatched missed runs when the PC started.
Use `./register_windows_schedule.ps1 -EnableLocalFallback` only to opt back into
that local fallback. `dispatch_daily_workflow.ps1` also remains available manually.

The weekly sleep workflow is manual and requires a fresh unpublished source script.

To prepare a new 3–5 hour daily documentary, run
`python generate_long_episode.py --extended` or queue a script with
`"extended_runtime": true`. The generator starts with 18 chapters. The renderer
measures the synthesized narration before sourcing visuals and verifies the
finished video's duration before publication. Existing scripts retain their
authored length. The pilot combines three previously unpublished astronomy
scripts into one documentary with two companion Shorts.

Through December 31, 2026 in Vietnam, the daily workflow selects new 3–5 hour
episodes with four or five companion Shorts. On an empty eligible queue, it
generates a new documentary and four Shorts using `GEMINI_API_KEY`.
Wednesday and Saturday remain rest days. To add two Shorts to the completed
pilot, dispatch the daily workflow with
`companion_recipe=companion_episodes/extra_long_20261221_what_glows_in_the_space_between_worlds.json`.
The extra Shorts use a separate checkpoint and the pilot's existing YouTube ID.

Documentary descriptions can list verified reference links from the script's
`source_links`. Real footage can also come from Wikimedia Commons files labeled
Public Domain or CC0. The render manifest records the file page and license for
these clips.

## Publishing recovery

Narration uses `edge-tts` 7.4.2 or newer so interrupted WebSocket responses are
retried or rejected instead of accepting truncated audio. Repeatedly failing
requests are split into smaller pieces with the same voice and rate. Each
completed piece and its subtitle timing are saved atomically under `work/**/*.tts/`,
keyed by text, voice, rate and the library version. Daily retry caches include
these checkpoints, so a failed chapter resumes without repeating completed TTS
requests. Final MP3/SRT files are replaced only after the whole chapter succeeds.

The daily, long-form, weekly sleep and standalone upload commands use a shared
publishing journal. Each slot records its render hashes, upload intent and
YouTube video ID. Repair uploads also record their intent before inserting a
replacement. Receipts are saved before captions, thumbnails, comments or
translations. An unfinished episode can resume on a rest day. A script
fingerprint prevents reuse of a checkpoint after the script has changed.

Local publishing uses private visibility and retains renders by default.
`--cleanup` removes the finished episode's artifacts after successful
archiving. The production workflows explicitly select public visibility.
`--dry-run` on publishing commands prints the proposed work without moving
scripts, writing state, rendering or calling external services.

If an upload loses its response, retry the same command. The uploader checks
the authenticated channel for the exact marker, including on private videos.
Recovery accepts a matching video only after YouTube reports it as processed.
If the marker is absent, ambiguous or still processing, the pipeline stops.

After inspecting YouTube Studio, use the reconciliation command for a publishing
journal. It checks for a processed match again and records that video's ID.

```sh
python -m drift_beyond.application.reconcile_upload --journal queue/publishing/EPISODE.json --slot long
```

Use `--confirmed-absent` only after verifying that YouTube did not create a video
for the marker. This resets the affected slot to rendered. For production
checkpoints, run from a current checkout of `main` with
`PUBLISH_CHECKPOINT_GIT=true` so the updated checkpoint reaches Actions before
the next dispatch. The weekly command can be retried with the original source
path after it has already moved into `queue/sleep/done`.

## Runtime state

Runtime state lives in `.runtime/state.sqlite3`. It contains publishing and
repair checkpoints, published titles, media reservations and comment IDs.
On first read, entries without a database row fall back to their existing JSON
files. The next write stores them in SQLite. Keep the database when removing
render output or moving a local workspace. Stop the publisher before copying
the database for a backup or migration.

Production runs on ephemeral GitHub-hosted runners. With
`PUBLISH_CHECKPOINT_GIT=true`, SQLite exports compatible JSON snapshots for
the next runner. The publisher pushes intent and receipts before progressing,
and checkpoints the completed journal together with the archived script.
Actions serializes the workflows, and the process lock serializes publishers
within a workspace on one machine. Every upload intent includes a unique attempt
ID, so runners competing for the same slot conflict before a second insert.
Within SQLite, the journal write also checks that the previously read state is
still current.

Actions caches completed renders and selected intermediate artifacts for
retries. Cache retention is best effort. The separate publishing checkpoints
remain available after render cache eviction.

## Validation and metrics

CI runs Ruff, Mypy and the test suite with branch coverage. GitHub Actions reports
coverage across the package and requires 65% branch coverage for queue selection,
publishing policy, journal transitions, recovery and alerts. A separate CI job
scans the production lockfile with pip-audit. To reproduce the checks locally:

```sh
python -m pip install -r requirements.lock -r requirements-dev.txt
python -m ruff check .
python -m mypy
python -m coverage run -m unittest discover -s tests
python -m coverage report
python -m coverage json
python tests/check_publishing_coverage.py coverage.json
python -m pip_audit --disable-pip --no-deps -r requirements.lock
```

Local runs append structured JSON events to
`.runtime/publishing-events.jsonl`. The daily and weekly Actions summaries
report successful publishing slots over attempted slots, successful recoveries
over automatic reconciliation attempts, and mean duration of successful renders.
Previously uploaded slots are excluded from the success-rate denominator.
Reused artifacts are excluded from the render-time average. Actions retains
the JSONL for each run as an artifact.

## Post-deployment verification and alerts

Run the daily workflow with `verify_only=true` to check the deployed credentials,
duplicate guard and queue selection without publishing. It skips rendering,
comments and queue commits.

To exercise the real upload boundary, provide a new case ID to the private
smoke command. It renders a synthetic test clip, uploads it as private, simulates
a lost receipt, then recovers the exact video by marker. A retry with the same
case resumes the existing checkpoint. Test videos stay private and are retained
for inspection.

```sh
python -m drift_beyond.application.youtube_smoke --case release-001 --create-private
```

On the deployed branch, dispatch **Verify private YouTube smoke video** with the
same case and the returned video ID. The workflow queries the actual channel
and requires the same processed, private, unscheduled video.

**Publishing monitor** runs after daily and weekly jobs and every three hours.
It surfaces failed, cancelled or timed-out publishing runs, jobs that overrun
their configured time limits, jobs queued for four hours, a missing daily
schedule for 36 hours, and unresolved checkpoints older than 24 hours. Alerts
appear as GitHub Actions error annotations and a failed monitor run. GitHub
Actions notification settings control delivery outside the run.

## Last diagnosed production failure (2026-12-17)

Later retries `49967277967` and `49967943563` failed on an image search for
`NASA Yarkovsky animation`. The upload fix changed the old all-code cache key,
and the original 10.48 GB cache was no longer present when inspected. Retrying
therefore selected new sources rather than uploading the completed documentary.

The owner requested broader searches. Long documentaries and Shorts now remove
provider/format words from specialist queries and expand asteroid topics to
asteroid, Bennu, OSIRIS REx, asteroid belt and solar system context. Documentary
context is labeled illustrative; Shorts using context carry an illustrative label.
Pexels photo searches now paginate up to 800 candidates, with search responses
cached within each run. Provider failures report HTTP status or exception type;
missing API keys are reported without exposing secrets. Only PEXELS_API_KEY is
configured among the optional stock providers; PIXABAY_API_KEY remains absent.
Source uniqueness, real-footage requirements and uncertain-upload blocking remain.

Run `49957955194` rendered the 82.8-minute asteroid documentary, then failed on
the first resumable upload chunk with `httplib2.error.RedirectMissingLocation`.
The custom authenticated HTTP transport treated YouTube's `308 Resume Incomplete`
response as a redirect. It now excludes 308 from redirect codes, matching Google's
client transport while keeping the 120-second timeout.

Authenticated inspection found video `RJHiOzgbZdU` with the exact publishing marker,
zero duration, `uploadStatus: uploaded` and `processingStatus: processing`. This is
not a verified completed documentary. The journal remains `uploading`; do not mark
it uploaded merely because the marker exists. If it becomes processed, retrying
can recover its ID. Otherwise inspect/remove the incomplete video with owner
approval, confirm no matching upload remains, reset only the long slot to
`rendered`, commit the journal, and retry. Both Shorts have not started. The failed
run saved its output/work cache; code changes can invalidate cache/render versions.

The fix and conservative reconciliation behavior pass all 47 local tests,
including a real httplib2 308 response without a Location header.

## Earlier rendering failure (2026-12-15)

Run `49459403413` was dispatched by Windows at 10:59 Vietnam time. It failed during
rendering with `Unused documentary sources exhausted for 'Delta Cephei variable'`.
Run `49480797671`, dispatched independently of Windows at 13:37, failed at the
same query. The exact NASA search has no video results. The Pexels adapter also
stopped after the first 15 results, making exhaustion premature.

The owner approved relevant illustrative footage on 2026-12-15. The Cepheid script
now specifies chapter-specific `context_visual_queries` for star fields and
observatories. Rendering tries the original query first, then those explicit
queries; contextual shots display an `ILLUSTRATIVE FOOTAGE` or `ILLUSTRATIVE IMAGE`
caption and are identified in the source manifest. Searches now also broaden
specialist asteroid topics as described above. Pexels video searches paginate up to 800 candidates and
cache successful search pages within a run to reduce API usage. Short clips are
filtered by reported duration before download and verified with FFmpeg afterward.
Strict source uniqueness and footage requirements remain enforced.

`GEMINI_API_KEY` is also absent from GitHub
Secrets: when the queued scripts run out, the pipeline skips new video production.
