"""Compare a script against the complete local episode archive."""
import json
from pathlib import Path
from drift_beyond.domain.content import _keywords, _jaccard, _sentences

def check_episode_uniqueness(candidate_path: Path, queue_dir: Path) -> list[str]:
    """Return list of duplication warnings/violations for `candidate_path` vs done & pending episodes."""
    issues: list[str] = []
    cand = json.loads(candidate_path.read_text(encoding="utf-8-sig"))
    if not isinstance(cand, dict):
        return issues
    cand_title = str(cand.get("title", "")).strip()
    cand_kw = _keywords(cand_title)
    cand_sents = _sentences(cand)

    compare_files = sorted(queue_dir.rglob("*.json")) + sorted((queue_dir.parent / "episodes").glob("*.json"))
    for other_path in compare_files:
        if other_path.name == "published_history.json" or other_path.resolve() == candidate_path.resolve():
            continue
        try:
            other = json.loads(other_path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(other, dict) or not other.get("scenes"):
            continue
        other_title = str(other.get("title", "")).strip()
        if cand_title.lower() == other_title.lower():
            issues.append(f"EXACT_TITLE_DUP vs {other_path.name}: {other_title}")
            continue
        sim = _jaccard(cand_kw, _keywords(other_title))
        if sim >= 0.65:
            issues.append(f"SIMILAR_TOPIC ({sim:.0%}) vs {other_path.name}: '{other_title}'")

        shared_sents = cand_sents & _sentences(other)
        if shared_sents:
            issues.append(f"REPEATED_NARRATION ({len(shared_sents)} sentences) vs {other_path.name}")
    return issues
