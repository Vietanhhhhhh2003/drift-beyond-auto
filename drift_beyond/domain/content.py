"""Pure content comparison rules."""
import re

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
