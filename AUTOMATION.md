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

## Publishing recovery

The daily pipeline records the documentary and each Short separately under
`queue/publishing/<episode>.json`. It calls the uploader directly and receives a
video ID, rather than parsing console output. Intent is committed and pushed
before each YouTube insert; the returned ID is saved and pushed before caption,
thumbnail, comment or translation work. A failed checkpoint push stops progress.
Unfinished episodes resume even on rest days or when today's documentary already
exists. Finished uploads are skipped; only missing videos are rendered/uploaded.
The script's SHA-256 fingerprint prevents silent reuse after a script edit.

Interrupted inserts are reconciled against exact marker tags in the authenticated
channel's uploads, including private videos. A match is accepted only when YouTube
reports `uploadStatus: processed`; incomplete, processing or failed videos block
recovery for operator inspection. A missing match after an `uploading`
intent is **uncertain**, not proof that the upload failed: publishing stops instead
of inserting again. Retry later to allow YouTube to expose a completed upload.
If still blocked, an operator must inspect YouTube Studio and the marker tag:

- If the video exists, record its verified ID and `phase: uploaded` for that slot.
- Only after confirming no video was created, reset that slot to `phase: rendered`
  and retry. Keep the fingerprint, render hashes and other slots unchanged.
- Commit/push the resolved journal to `main` before dispatching again. Never
  delete the journal simply to bypass an uncertain upload.

GitHub serializes publishing workflows. A process lock also prevents concurrent
daily publishers on one machine. These locks do not coordinate publishers on
different machines; run production exclusively through GitHub Actions.
`PUBLISH_CHECKPOINT_GIT=true` enables remote journal checkpoints in the daily
workflow. Local runs save journals on disk unless explicitly configured otherwise.

Actions caches `output/`, chapter narration/subtitles and individual visual shots
across attempts with a rendering/dependency-specific key. It omits duplicate
chapter concatenations, mixed audio and ambient WAV files to reduce cache size.
Upload-only code changes keep the render cache valid. Finished renders are reused
only when their SHA-256 hashes match the journal.
Long renders also resume existing chapter/shot checkpoints. Cache retention is
best effort: eviction or abrupt runner loss can require rendering again, while
the separately committed upload journal still prevents blind re-upload.

Daily duplicate checks now live in `application/publishing_policy.py`. API errors
stop new production, including forced runs. `force_run` overrides rest days only;
it keeps daily duplicate protection. The unused `publish_at` workflow input was
removed because it previously bypassed checks without scheduling the pipeline.
The standalone uploader retains its explicit `--publish-at` option.

Captions, thumbnails, comments and translations are best effort after an upload
receipt; they do not cause another video insert. Automatically repairing missing
optional metadata is not part of this recovery mechanism. The Actions summary
lists journal progress and video URLs. The weekly sleep workflow does not yet use
this per-video journal; its recovery behavior is unchanged.

Production and the separate Python validation workflow use `requirements.lock`.
Validation runs on code pushes and pull requests, without YouTube credentials or
publishing. A code deployment changes future runs; a running job keeps its loaded
pipeline until completion.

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
