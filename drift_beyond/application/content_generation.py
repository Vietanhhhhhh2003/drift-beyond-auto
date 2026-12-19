"""Generate original long documentary episode JSONs with Gemini or local Codex."""

from __future__ import annotations

from drift_beyond.infrastructure.queue import load_published_titles
from drift_beyond.domain.schemas import validate_episode
from drift_beyond.paths import PROJECT_ROOT

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from drift_beyond.domain.content import _keywords

GEMINI_MODELS = ("gemini-3.8-flash", "gemini-3.5-flash-lite")
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:48] or "long_doc"


def _extract_json_block(raw: str) -> dict:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def _call_gemini(api_key: str, prompt: str, *, temperature: float = 0.75, max_tokens: int = 8192) -> str:
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    last_error = "No candidate text"
    for model in GEMINI_MODELS:
        url = GEMINI_ENDPOINT.format(model=model)
        for attempt in range(3):
            try:
                resp = requests.post(url, headers={"x-goog-api-key": api_key}, json=payload, timeout=120)
                if not resp.ok:
                    last_error = f"{model} returned HTTP {resp.status_code}"
                if resp.status_code in (429, 500, 503):
                    time.sleep(3 * (attempt + 1))
                    continue
                if not resp.ok:
                    break
                data = resp.json()
                candidates = data.get("candidates") or []
                candidate = candidates[0] if candidates else {}
                parts = candidate.get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if text:
                    return text
                last_error = f"{model} returned no narration text"
            except (requests.RequestException, ValueError) as exc:
                last_error = f"{model} request failed: {type(exc).__name__}"
                time.sleep(2)
    raise RuntimeError(f"Gemini API call failed across models: {last_error}")


def _call_codex(prompt: str) -> str:
    codex_exe = shutil.which("codex")
    if not codex_exe:
        raise RuntimeError("codex CLI not found in PATH.")
    command = [codex_exe, "exec", "-s", "read-only", "--ephemeral"]
    model = os.getenv("DRIFT_CODEX_MODEL", "").strip()
    if model:
        command.extend(["--model", model])
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf:
        out_file = Path(tf.name)
    try:
        proc = subprocess.run(
            [*command, "-o", str(out_file), "-"],
            input=prompt,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"codex exec failed with exit code {proc.returncode}")
        text = out_file.read_text(encoding="utf-8", errors="replace").strip()
        if not text:
            raise RuntimeError("codex exec returned empty output")
        return text
    finally:
        out_file.unlink(missing_ok=True)


def _call_llm(provider: str, api_key: str, prompt: str, *, temperature: float = 0.75, max_tokens: int = 8192) -> str:
    if provider == "codex":
        return _call_codex(prompt)
    return _call_gemini(api_key, prompt, temperature=temperature, max_tokens=max_tokens)


def collect_existing_titles(base_dir: Path) -> list[str]:
    """Gather all titles from published_history, queue/, queue/done/, queue/long/, and optionally YouTube."""
    titles: list[str] = []
    seen_lower: set[str] = set()

    def add_title(t: str) -> None:
        t_clean = str(t).strip()
        if t_clean and t_clean.lower() not in seen_lower:
            seen_lower.add(t_clean.lower())
            titles.append(t_clean)

    for title in sorted(load_published_titles(base_dir / "queue" / "published_history.json")):
        add_title(title)

    for folder in (
        base_dir / "queue",
        base_dir / "queue" / "done",
        base_dir / "queue" / "long",
        base_dir / "queue" / "long" / "done",
    ):
        if not folder.is_dir():
            continue
        for f in folder.glob("*.json"):
            if f.name == "published_history.json":
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8-sig"))
                if data.get("title"):
                    add_title(data["title"])
            except Exception:
                pass

    # Also check live YouTube channel if credentials exist locally
    secrets = base_dir / "client_secrets.json"
    token = base_dir / "youtube_token.json"
    if secrets.is_file() and token.is_file():
        try:
            from drift_beyond.infrastructure.youtube import get_youtube_service

            yt = get_youtube_service(secrets, token)
            upl = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
            next_page = None
            for _ in range(3):
                pl = yt.playlistItems().list(part="snippet", playlistId=upl, maxResults=50, pageToken=next_page).execute()
                for it in pl.get("items", []):
                    add_title(it["snippet"]["title"])
                next_page = pl.get("nextPageToken")
                if not next_page:
                    break
        except Exception:
            pass

    return titles


def is_duplicate_title(candidate: str, existing_titles: list[str]) -> str | None:
    cand_norm = candidate.strip().lower()
    cand_tokens = _keywords(candidate)
    for ex in existing_titles:
        ex_norm = ex.strip().lower()
        if cand_norm == ex_norm:
            return ex
        ex_tokens = _keywords(ex)
        if cand_tokens and ex_tokens:
            overlap = len(cand_tokens & ex_tokens) / max(1, min(len(cand_tokens), len(ex_tokens)))
            if overlap >= 0.65:
                return ex
    return None


def generate_long_episode(
    api_key: str,
    base_dir: Path,
    out_dir: Path,
    *,
    provider: str = "auto",
    topic: str = "",
    parts_count: int | None = None,
    words_per_part: int = 1900,
    extended: bool = False,
    shorts_count: int = 2,
) -> Path:
    """Generate a long documentary and its companion Shorts."""
    if parts_count is None:
        parts_count = 18 if extended else 6
    if parts_count < 1 or words_per_part < 1:
        raise ValueError("Chapter count and words per chapter must be positive.")
    resolved_provider = provider
    if resolved_provider == "auto":
        resolved_provider = "gemini" if api_key else "codex"
    existing_titles = collect_existing_titles(base_dir)
    avoid_list = "\n".join(f"- {t}" for t in existing_titles)
    topic_instruction = f"Cover this assigned subject: {topic}." if topic else (
        "Pick a fresh cosmic, planetary, astrophysical, or abyssal deep-ocean mystery."
    )

    outline_prompt = f"""You are the head writer for "Drift Beyond", a calm English Space & Deep-Sea sleep documentary YouTube channel.

Create a 100% ORIGINAL, NEVER-BEFORE-COVERED long documentary concept with exactly {parts_count} distinct chapters.
Give each chapter a different scientific question, observation or discovery. Build on earlier findings without retelling them.
Include exactly {shorts_count} Shorts. After the first two examples below, use the same fields for each additional Short
and make it about a different observation, mechanism, discovery or misconception from another chapter.
Draw on different research institutions where relevant, such as NASA, ESA, ESO, ALMA, NOAA Ocean Exploration,
USGS, MBARI and published research. Distinguish observations from hypotheses and do not invent quotes or sources.
CRITICAL ANTI-DUPLICATE RULE: Do NOT repeat, paraphrase, or overlap any of these existing channel topics/titles:
{avoid_list}

{topic_instruction}

Return ONLY valid JSON (no markdown fences) with this exact structure:
{{
  "title": "Punchy 35-55 char curiosity title (no '(Calm Space Documentary)' suffix yet)",
  "thumbnail_text": "2-4 ALL CAPS WORDS FOR THUMBNAIL",
  "short_hook": "Punchy 1-sentence 5-second hook for Shorts",
  "description": "2-paragraph YouTube description inviting viewers to relax or sleep while exploring this mystery. Omit runtime claims because the actual duration is measured during rendering.",
  "tags": ["space documentary", "sleep documentary", "deep sea", "astronomy", "drift beyond", "...5 more topic tags"],
  "parts": [
    {{
      "chapter_title": "Part title (4-8 words)",
      "visual_query": "2-4 word NASA/deep-sea search query for visuals",
      "context_visual_queries": ["Two or three broader searches for distinct, scientifically relevant illustrative footage"],
      "chapter_focus": "2-sentence outline of what this 15-minute chapter explores"
    }}
  ],
  "short_clips": [
    {{
      "title": "SHORT 1 ALL CAPS TITLE #shorts",
      "hook": "Short 3-5 word overlay hook",
      "visual_query": "2-4 word NASA/ocean query",
      "narration": "95-115 word punchy Short script starting with an immediate paradox or scale hook and ending with: Find the full documentary on Drift Beyond."
    }},
    {{
      "title": "SHORT 2 ALL CAPS TITLE #shorts",
      "hook": "Short 3-5 word overlay hook",
      "visual_query": "2-4 word NASA/ocean query",
      "narration": "95-115 word punchy Short script from a different angle of this documentary, ending with: Find the full documentary on Drift Beyond."
    }}
  ]
}}"""

    outline: dict | None = None
    for attempt in range(3):
        raw_outline = _call_llm(resolved_provider, api_key, outline_prompt, temperature=0.85,
                                max_tokens=8192 if extended else 4096)
        try:
            parsed = _extract_json_block(raw_outline)
        except json.JSONDecodeError:
            print(f"Outline attempt {attempt + 1} did not return complete JSON; retrying...")
            continue
        if not isinstance(parsed, dict) or not str(parsed.get("title", "")).strip():
            print(f"Outline attempt {attempt + 1} did not include a documentary title; retrying...")
            continue
        if extended and len(parsed.get("parts", [])) != parts_count:
            print(f"Outline attempt {attempt + 1} did not include {parts_count} chapters; retrying...")
            continue
        if len(parsed.get("short_clips", [])) != shorts_count:
            print(f"Outline attempt {attempt + 1} did not include {shorts_count} Shorts; retrying...")
            continue
        dup = is_duplicate_title(parsed.get("title", ""), existing_titles)
        if not dup:
            outline = parsed
            break
        print(f"Outline attempt {attempt + 1} collided with '{dup}'; retrying...")

    if outline is None:
        raise RuntimeError("Could not generate a complete, non-duplicate documentary outline after 3 attempts.")

    doc_title = str(outline["title"]).strip()
    if "documentary" not in doc_title.lower():
        full_title = f"{doc_title} (Calm Sleep Documentary)"
    else:
        full_title = doc_title

    parts_outline = outline.get("parts", [])[:parts_count]
    scenes: list[dict] = []
    words_written = 0
    for idx, p in enumerate(parts_outline, start=1):
        ch_title = str(p.get("chapter_title", f"Chapter {idx}")).strip()
        v_query = str(p.get("visual_query", "deep space nebula")).strip()
        focus = str(p.get("chapter_focus", "")).strip()
        words_this_chapter = words_per_part
        if extended:
            remaining_chapters = len(parts_outline) - idx + 1
            remaining_words = parts_count * words_per_part - words_written
            words_this_chapter = max(1, round(remaining_words / remaining_chapters))

        part_prompt = f"""You are writing Chapter {idx} of {len(parts_outline)} for the calm sleep documentary "{full_title}".
Chapter title: "{ch_title}"
Chapter focus: {focus}

Write approximately {words_this_chapter} words of soothing, vivid, scientifically accurate English narration meant for viewers falling asleep or relaxing.
Rules:
- Continuous spoken prose ONLY (no headings, no bullet points, no sound cues, no stage directions, no markdown).
- Chapter 1 must open in the very first sentence with an unforgettable scale/paradox hook (no "Welcome back" or generic intro).
- Later chapters flow naturally with gentle, hypnotic pacing, rich sensory imagery, and clear scientific storytelling.
- Develop only this chapter's focus. Add new observations, evidence and explanations throughout the chapter.
- Target length: ~{words_this_chapter} words. Stay within 10% of this length and finish the last sentence."""

        narration = _call_llm(resolved_provider, api_key, part_prompt, temperature=0.72, max_tokens=8192)
        narration = re.sub(r"\s+", " ", narration).strip()
        chapter_words = len(narration.split())
        words_written += chapter_words
        scenes.append({
            "chapter_title": ch_title,
            "query": v_query,
            "visual_query": v_query,
            "context_visual_queries": p.get("context_visual_queries", []),
            "narration": narration,
            "subtitle_text": ch_title,
        })
        print(f"  Generated Chapter {idx}/{len(parts_outline)}: {ch_title} ({chapter_words} words)")
        time.sleep(1.5)

    episode = {
        "title": full_title,
        "thumbnail_text": outline.get("thumbnail_text", doc_title.upper()[:24]),
        "short_hook": outline.get("short_hook", doc_title),
        "description": outline.get("description", f"Drift into deep sleep with {full_title}."),
        "tags": outline.get("tags", ["space documentary", "sleep documentary", "drift beyond"]),
        "voice": "en-US-AndrewNeural",
        "scenes": scenes,
        "short_clips": outline.get("short_clips", []),
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if extended:
        if not 27_000 <= words_written <= 39_000:
            raise RuntimeError(f"Extended script has {words_written:,} words; expected 27,000–39,000 before narration.")
        episode["extended_runtime"] = True

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"long_{stamp}_{_slugify(doc_title)}.json"
    validate_episode(episode, out_path)
    out_path.write_text(json.dumps(episode, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved new long episode -> {out_path}")
    return out_path


def main() -> None:
    base_dir = PROJECT_ROOT
    parser = argparse.ArgumentParser(description="Generate original long documentaries with Gemini or Codex.")
    parser.add_argument("--out-dir", type=Path, default=base_dir / "queue" / "long")
    parser.add_argument("--count", type=int, default=1, help="Number of long episodes to generate.")
    parser.add_argument("--provider", choices=["auto", "gemini", "codex"], default="auto")
    parser.add_argument("--topic", default="", help="Optional subject for a single documentary.")
    parser.add_argument("--parts", type=int, help="Chapters per episode (default: 6, or 18 with --extended).")
    parser.add_argument("--words-per-part", type=int, default=1900)
    parser.add_argument("--extended", action="store_true", help="Generate a script for a 3-5 hour documentary.")
    parser.add_argument("--shorts", type=int, choices=(2, 4, 5), default=2)
    args = parser.parse_args()
    if args.topic and args.count != 1:
        parser.error("--topic requires --count 1.")

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if args.provider == "gemini" and not api_key:
        raise SystemExit("Missing GEMINI_API_KEY environment variable.")
    if args.provider == "auto" and not api_key and not shutil.which("codex"):
        raise SystemExit("Neither GEMINI_API_KEY nor codex CLI is available.")

    for i in range(args.count):
        print(f"Generating long episode {i + 1}/{args.count}...")
        generate_long_episode(
            api_key,
            base_dir,
            args.out_dir,
            provider=args.provider,
            topic=args.topic,
            parts_count=args.parts,
            words_per_part=args.words_per_part,
            extended=args.extended,
            shorts_count=args.shorts,
        )


if __name__ == "__main__":
    main()
