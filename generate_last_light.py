"""Build the approved The Last Light season using Gemini."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import os
import re
import time

import requests

from drift_beyond.domain.schemas import validate_episode

API = "https://generativelanguage.googleapis.com/v1beta"
MODEL_PRIORITY = ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3-flash-preview",
                  "gemini-2.5-flash", "gemini-2.5-flash-lite")
MIN_WORDS, MAX_WORDS = 1500, 2150
MEDIA = {
    1: "https://oceanexplorer.noaa.gov/multimedia/okeanos-explorations-express-ex2301-gallery-media-ctd-cast-top/",
    2: "https://oceanexplorer.noaa.gov/multimedia/explorations-19gulfofalaska-logs-aug1-media-video-marine-snow/",
    3: "https://oceanexplorer.noaa.gov/multimedia/video-playlist-ex2107-watercolumn/",
    6: "https://oceanexplorer.noaa.gov/multimedia/okeanos-explorations-express-ex2301-gallery-media-ex2301-dive01-squid/",
    8: "https://oceanexplorer.noaa.gov/multimedia/video-playlist-column-midwaterex/",
    9: "https://oceanexplorer.noaa.gov/multimedia/video-shorts-ex1703-twosquids/",
    11: "https://oceanexplorer.noaa.gov/ex2104-dive20/",
    12: "https://oceanexplorer.noaa.gov/expedition/21scattering-layer/",
}


def read_plan():
    content = Path("THE_LAST_LIGHT_2027_01.md").read_text(encoding="utf-8-sig")
    parts = re.split(r"^### (\d{2}) \u00b7 (\d{2})/01 \u00b7 (.+)\n", content, flags=re.M)
    episodes = []
    for number, day, title, raw in zip(parts[1::4], parts[2::4], parts[3::4], parts[4::4]):
        body = raw.split("\n## ")[0]
        opener = re.search(r"^\*\*[^*]+:\*\* \u201c(.+)\u201d$", body, re.M)
        chapters = re.findall(r"^\d\. \*\*(.+?)\.?\*\* (.+)$", body, re.M)
        links = re.findall(r"\[[^\]]+\]\((https?://[^)]+)\)", body)
        links.extend(filter(None, [MEDIA.get(int(number)), "https://oceanexplorer.noaa.gov/ocean-fact/deep-ocean/"]))
        assert opener and len(chapters) == 6, number
        episodes.append((int(number), day, title, opener[1], chapters, list(dict.fromkeys(links))))
    assert len(episodes) == 22
    return episodes


class Gemini:
    def __init__(self):
        self.headers = {"x-goog-api-key": os.environ["GEMINI_API_KEY"]}
        r = requests.get(f"{API}/models", params={"pageSize": 1000}, headers=self.headers, timeout=35)
        if not r.ok:
            raise RuntimeError(f"Cannot list Gemini models: HTTP {r.status_code}")
        names = {m["name"].removeprefix("models/") for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])}
        self.models = [m for m in MODEL_PRIORITY if m in names]
        self.models += sorted(m for m in names if m not in self.models and "flash" in m
                              and not any(t in m for t in ("audio", "image", "tts", "live", "robotics")))
        if not self.models:
            raise RuntimeError("No compatible Gemini text model is available to the configured key.")
        print(f"Available models: {', '.join(self.models[:5])}", flush=True)

    def __call__(self, prompt, tokens=10000):
        last = "no response"
        for i in range(8):
            model = self.models[min(i // 2, len(self.models) - 1)]
            experimental = model.startswith(("gemini-3-", "gemini-3."))
            config = {"temperature": 0.72, "maxOutputTokens": tokens,
                      "thinkingConfig": {"thinkingLevel": "MINIMAL"} if experimental else {"thinkingBudget": 0}}
            body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": config}
            try:
                url = f"{API}/models/{model}:generateContent"
                r = requests.post(url, json=body, headers=self.headers, timeout=290)
                if r.status_code == 400:
                    config.pop("thinkingConfig")
                    r = requests.post(url, json=body, headers=self.headers, timeout=290)
                if r.status_code in {401, 403}:
                    raise RuntimeError(f"Gemini rejected the configured credential (HTTP {r.status_code}).")
                if r.ok:
                    c = (r.json().get("candidates") or [{}])[0]
                    last = f"{model} {c.get('finishReason')}"
                    if c.get("finishReason") == "STOP":
                        text = "".join(p.get("text", "") for p in c.get("content", {}).get("parts", [])
                                       if not p.get("thought")).strip()
                        if text:
                            return text
                else:
                    last = f"{model} HTTP {r.status_code}"
            except requests.RequestException as exc:
                last = f"{model} {type(exc).__name__}"
            print(f"Retrying generation: {last}", flush=True)
            time.sleep(min(42, 4 * (i + 1)))
        raise RuntimeError(f"No complete model output: {last}")


def sections(text):
    parts = re.split(r"^\s*(?:#+\s*|\*\*)?SECTION ([123])(?:\*\*)?\s*:?\s*$", text, flags=re.M | re.I)
    return {int(index): " ".join(body.split()) for index, body in zip(parts[1::2], parts[2::2])}


def valid(text):
    return MIN_WORDS <= len(text.split()) <= MAX_WORDS and "http" not in text and bool(
        re.search(r"""[.!?]['"\u201d]?$""", text))


def chapter(provider, ep, ix, cache):
    number, day, title, opener, plan, links = ep
    path = cache / f"{number:02d}-{ix + 1}.json"
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if len(saved) == 3 and all(map(valid, saved)):
            return saved
    outline = "\n".join(f"{i}. {name}: {brief}" for i, (name, brief) in enumerate(plan, 1))
    chapter_title, focus = plan[ix]
    common = f"""Write finished English voice-over for a calm Drift Beyond sleep documentary.
The Last Light, episode {number}: {title}. Write ONLY chapter {ix + 1}, {chapter_title}.
Focus (editorial note in Vietnamese): {focus}
Full chapter sequence for continuity; do not cover adjacent chapters' material:
{outline}
Background references for factual grounding: {', '.join(links)}
Tell a specific, forward-moving observation. Keep language vivid but unhurried. Develop concrete observations,
real mechanisms, measurement limitations, and meaningful comparisons. Add distinct information in each paragraph.
Use only supported details, with no invented expeditions, data, quotes, footage, or individual animal behavior.
Mark imagined viewpoints naturally. No fake exact readings. A CTD illustration is not a light sensor measurement.
Output only numbered section markers and continuous spoken prose. No headings beyond markers, citations, bullet points,
camera cues, artificial delays, lists, or recaps. Every section finishes with a full sentence. Avoid rhetorical repetition.
Section 1 develops the main scene and first evidence. Section 2 follows a distinct intermediate observation or process.
Section 3 interprets the evidence and advances to the next development.
Section length is strictly 1500-2150 words. Aim for 1760 words apiece, about 5280 words for all three.
Place 'SECTION 1', 'SECTION 2' and 'SECTION 3' alone on their own lines before the corresponding prose.
"""
    first = f'When writing section 1, open with this exact spoken hook: "{opener}"' if ix == 0 else ""
    draft = sections(provider(f"{common}\n{first}\nNow produce all three sections."))
    for part in (1, 2, 3):
        if valid(draft.get(part, "")):
            continue
        for _ in range(4):
            retry = f"""Now produce only SECTION {part}, first line exactly SECTION {part}.
Write a continuous, complete 1760-word spoken sequence. The other sections already address their roles.
Add fresh specific observations and consequences within this section's role to reach the target."""
            prose = sections(provider(f"{common}\n{first if part == 1 else ''}\n{retry}", 4800)).get(part, "")
            if valid(prose):
                draft[part] = prose
                break
            print(f"Repair episode {number:02d} chapter {ix + 1} section {part}: {len(prose.split())} words", flush=True)
        if not valid(draft.get(part, "")):
            raise RuntimeError(f"Episode {number:02d} chapter {ix + 1} section {part} did not reach the target.")
    result = [draft[part] for part in (1, 2, 3)]
    path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print(f"Episode {number:02d} chapter {ix + 1}: {sum(len(s.split()) for s in result):,} words", flush=True)
    return result


def write_episode(provider, ep, output, cache):
    number, day, title, opener, plan, links = ep
    slug = re.sub("[^a-z0-9]+", "_", title.lower()).strip("_")
    path = output / f"long_202701{day}_the_last_light_{number:02d}_{slug}.json"
    if path.exists():
        return
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(chapter, provider, ep, ix, cache) for ix in range(6)]
        texts = [text for job in jobs for text in job.result()]
    words = sum(len(text.split()) for text in texts)
    if not 27000 <= words <= 39000 or len(set(texts)) != 18:
        raise RuntimeError(f"Episode {number:02d} did not pass script length / uniqueness checks: {words:,} words.")
    structure = "\n".join(f"{name}: {focus}" for name, focus in plan)
    prompt = f"""Return one JSON object with English YouTube metadata for an original deep-ocean sleep documentary,
{title}, chapter sequence below.
{structure}
Return keys description (do not claim a runtime), thumbnail_text, thumbnail_query, tags (list of strings),
scenes (18 objects: 3 consecutive per each of the six chapters), short_clips (4 objects).
Each scene object must have all fields chapter_title, visual_query, context_visual_queries (two exact 2-5 word searches
for different relevant documentary footage). Visual queries must be distinct, focused on recognizable footage subjects.
Avoid claiming a generic shot shows a rare species or real experiment. Each short must supply title with #shorts,
hook, visual_query, narration (80-100 words, a distinct fact grounded in the given chapter sequence).
Output only valid JSON. Do not provide long documentary narration in this JSON."""
    for _ in range(4):
        raw = provider(prompt, 6000)
        try:
            data = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
            if len(data["scenes"]) != 18 or len(data["short_clips"]) != 4:
                continue
            for scene, text in zip(data["scenes"], texts, strict=True):
                scene["narration"] = text
                scene["query"] = scene["visual_query"]
            data.update(title=f"{title} (Calm Sleep Documentary)", extended_runtime=True,
                        voice="en-US-AndrewNeural", source_links=links)
            validate_episode(data, path)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Completed episode {number:02d}: {words:,} words", flush=True)
            return
        except (ValueError, TypeError, KeyError):
            continue
    raise RuntimeError(f"Invalid metadata for episode {number:02d}.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    episodes = read_plan()[args.shard::args.shards]
    if args.plan_only:
        for number, day, title, *_ in episodes:
            print(f"{number:02d} 2027-01-{day} {title}")
        return
    provider = Gemini()
    output, cache = Path("generated"), Path("generation-checkpoints")
    output.mkdir(exist_ok=True)
    cache.mkdir(exist_ok=True)
    errors = []
    for ep in episodes:
        try:
            write_episode(provider, ep, output, cache)
        except Exception as error:
            errors.append(ep[0])
            print(f"Episode {ep[0]:02d} failed: {error}", flush=True)
    if errors:
        raise SystemExit(f"Failed episodes in this shard: {errors}")


if __name__ == "__main__":
    main()
