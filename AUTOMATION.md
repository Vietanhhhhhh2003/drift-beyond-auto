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

## Last diagnosed production failure (2026-12-15)

Run `49459403413` was dispatched by Windows at 10:59 Vietnam time. It failed during
rendering with `Unused documentary sources exhausted for 'Delta Cephei variable'`.
Run `49480797671`, dispatched independently of Windows at 13:37, failed at the
same query. The exact NASA search has no video results. The Pexels adapter also
stopped after the first 15 results, making exhaustion premature.

The owner approved relevant illustrative footage on 2026-12-15. The Cepheid script
now specifies chapter-specific `context_visual_queries` for star fields and
observatories. Rendering tries the original query first, then those explicit
queries; contextual shots display an `ILLUSTRATIVE FOOTAGE` or `ILLUSTRATIVE IMAGE`
caption and are identified in the source manifest. Other scripts retain their
existing search policy. Pexels video searches paginate up to 800 candidates and
cache successful search pages within a run to reduce API usage. Short clips are
filtered by reported duration before download and verified with FFmpeg afterward.
Strict source uniqueness and footage requirements remain enforced.

`GEMINI_API_KEY` is also absent from GitHub
Secrets: when the queued scripts run out, the pipeline skips new video production.
