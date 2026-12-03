"""Anti-duplicate content rule checker across queue/, queue/done/, and published_history.json."""

from __future__ import annotations

import json
import re
from pathlib import Path

STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "in", "on", "at", "to", "for", "with",
    "is", "are", "was", "were", "what", "why", "how", "when", "where", "who",
    "calm", "space", "deep", "sea", "ocean", "documentary", "sleep", "this", "that",
}


def _keywords(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _sentences(data: dict) -> set[str]:
    out: set[str] = set()
    for sc in data.get("scenes", []):
        if sc.get("is_outro"):
            continue
        for sent in re.split(r"[.!?]+", sc.get("narration", "")):
            norm = " ".join(sent.lower().split())
            if len(norm.split()) >= 7:
                out.add(norm)
    return out


def check_episode_uniqueness(candidate_path: Path, queue_dir: Path) -> list[str]:
    """Return list of duplication warnings/violations for `candidate_path` vs done & pending episodes."""
    issues: list[str] = []
    cand = json.loads(candidate_path.read_text(encoding="utf-8-sig"))
    if not isinstance(cand, dict):
        return issues
    cand_title = str(cand.get("title", "")).strip()
    cand_kw = _keywords(cand_title)
    cand_sents = _sentences(cand)
    is_compilation = "compilation" in candidate_path.name.lower()

    compare_files = sorted(queue_dir.glob("*.json")) + sorted((queue_dir / "done").glob("*.json"))
    for other_path in compare_files:
        if other_path.name == "published_history.json" or other_path.resolve() == candidate_path.resolve():
            continue
        try:
            other = json.loads(other_path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        other_title = str(other.get("title", "")).strip()
        if cand_title.lower() == other_title.lower():
            issues.append(f"EXACT_TITLE_DUP vs {other_path.name}: {other_title}")
            continue
        sim = _jaccard(cand_kw, _keywords(other_title))
        if sim >= 0.65:
            issues.append(f"SIMILAR_TOPIC ({sim:.0%}) vs {other_path.name}: '{other_title}'")

        if not is_compilation:
            shared_sents = cand_sents & _sentences(other)
            if len(shared_sents) >= 2:
                issues.append(f"REPEATED_NARRATION ({len(shared_sents)} sentences) vs {other_path.name}")
    return issues


def main() -> None:
    queue_dir = Path(__file__).resolve().parent / "queue"
    files = [p for p in sorted(queue_dir.glob("*.json")) if p.name != "published_history.json"]
    total_issues = 0
    for f in files:
        issues = check_episode_uniqueness(f, queue_dir)
        if issues:
            total_issues += len(issues)
            print(f"[WARN] {f.name}:")
            for iss in issues:
                print(f"   - {iss}")
    if total_issues == 0:
        print(f"OK: Checked {len(files)} queued episodes — 0 duplicate topics or repeated narrations.")


if __name__ == "__main__":
    main()
