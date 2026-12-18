"""Write publishing progress and recovery instructions to the Actions summary."""
import os
from pathlib import Path

from drift_beyond.infrastructure.runtime_state import RuntimeState
from drift_beyond.infrastructure.telemetry import metrics_lines
from drift_beyond.paths import PROJECT_ROOT


def main() -> None:
    lines = ["## Publishing result", "", f"Job status: {os.getenv('JOB_STATUS', 'local')}", ""]
    state = RuntimeState(PROJECT_ROOT)
    base = PROJECT_ROOT / "queue" / "publishing"
    for folder in [base, *(base / kind for kind in ("episode", "sleep", "standalone"))]:
        lines.extend(journal_lines(state, folder))

    lines.extend(metrics_lines(PROJECT_ROOT))
    lines += ["Retries resume unfinished episodes before taking a new script.",
              "An uncertain upload is reconciled by marker tag. If no match is visible,",
              "publishing stops; inspect YouTube before manually resolving its journal."]
    result = "\n".join(lines) + "\n"
    print(result)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as stream:
            stream.write(result)


def journal_lines(state: RuntimeState, folder: Path) -> list[str]:
    lines = []
    for path in state.paths(folder):
        data = state.read(path)
        lines.append(f"### {data['episode']}")
        for slot, entry in data["slots"].items():
            video_id = entry.get("video_id")
            lines.append(f"- {slot}: https://youtu.be/{video_id}" if video_id
                         else f"- {slot}: {entry.get('phase', 'not started')}")
        lines.append("")
    return lines


if __name__ == "__main__":
    main()
