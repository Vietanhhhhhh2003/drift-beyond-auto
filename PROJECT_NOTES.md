# Drift Beyond project notes

Updated: 2026-12-16. Operational details: [AUTOMATION.md](AUTOMATION.md).

- Channel: Drift Beyond (`@DriftBeyondDocs`), English space and ocean documentaries.
- Production runs on GitHub Actions from `main`; the owner's PC may remain off.
- Vietnam schedule: 05:07, 06:37, 09:17 and 12:17, subject to GitHub delays.
- Long uploads normally run Monday, Tuesday, Thursday, Friday and Sunday.
  Wednesday and Saturday run comments only unless publishing is unfinished.
  A manual `force_run` overrides rest days while retaining duplicate protection.
- `run_long_pipeline.py` consumes the first pending script in `queue/long/`,
  checks uniqueness, renders a documentary and two Shorts, then uploads publicly.
  Completed scripts move to `queue/long/done/`; history is committed to GitHub.
- When the queue is empty, generation requires `GEMINI_API_KEY`. Without it,
  production skips the upload. This secret was absent when checked on 2026-12-16.
- Approved visuals: `archive-mixed-media-v2`, 80% footage and 20% stationary
  archive imagery by duration, forward playback at 30 fps, no source looping.
  Explicit contextual searches carry illustrative-source captions. Source
  uniqueness and minimum footage duration remain enforced.
- `reply_comments.py` checks up to 30 videos and posts at most 15 replies per run;
  persistent IDs prevent repeat replies across runs.
- The three-hour sleep workflow is manual and needs a fresh unpublished script.
- OAuth uses `YOUTUBE_CLIENT_SECRETS` and `YOUTUBE_TOKEN` in GitHub Secrets.
  On 2026-12-16, a revoked/expired refresh token was replaced after verifying the
  Drift Beyond channel and a successful refresh. Never commit credential files.
- Root scripts are compatibility entry points. Implementation lives under
  `drift_beyond/application`, `rendering`, `infrastructure` and `domain`.
- Validation: `python -m unittest discover -s tests -v`.
- Daily uploads checkpoint intent and IDs under `queue/publishing/`; retries
  resume missing videos. An uncertain insert blocks until reconciled with YouTube.
  See `AUTOMATION.md` for cache behavior, recovery and known limits.
