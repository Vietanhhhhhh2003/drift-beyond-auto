"""Write publishing progress and recovery instructions to the Actions summary."""
import json
import os
from pathlib import Path

from drift_beyond.paths import PROJECT_ROOT


def main() -> None:
    lines = ["## Publishing result", "", f"Job status: {os.getenv('JOB_STATUS', 'local')}", ""]
    for path in sorted((PROJECT_ROOT / "queue" / "publishing").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        lines.append(f"### {data['episode']}")
        for slot, entry in data["slots"].items():
            video_id = entry.get("video_id")
            lines.append(f"- {slot}: https://youtu.be/{video_id}" if video_id
                         else f"- {slot}: {entry.get('phase', 'not started')}")
        lines.append("")
    lines += ["Retries resume unfinished episodes before taking a new script.",
              "An uncertain upload is reconciled by marker tag. If no match is visible,",
              "publishing stops; inspect YouTube before manually resolving its journal."]
    result = "\n".join(lines) + "\n"
    print(result)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as stream:
            stream.write(result)


if __name__ == "__main__":
    main()
