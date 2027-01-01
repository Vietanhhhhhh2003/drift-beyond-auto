"""Build a 3-hour eye-friendly animated Sleep Documentary with channel branding & part indicators."""

from __future__ import annotations

from collections import defaultdict
from drift_beyond.domain.schemas import load_episode
from drift_beyond.paths import PROJECT_ROOT

import argparse
import asyncio
import hashlib
import json
import math
import os
import random
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from drift_beyond.rendering.ambient import generate_space_ambient
from drift_beyond.domain.subtitles import format_yt_timestamp
from drift_beyond.infrastructure.runtime_state import atomic_json
from drift_beyond.infrastructure.ffmpeg import get_media_duration, run_cmd
from drift_beyond.infrastructure.speech import synthesize_tts
from drift_beyond.rendering.mascot import ensure_space_mascot
from drift_beyond.infrastructure.media import fetch_nasa_media, selected_media_source
from drift_beyond.rendering.thumbnail import generate_thumbnail
from drift_beyond.infrastructure.content_history import check_episode_uniqueness
from drift_beyond.infrastructure.queue import load_published_titles
from drift_beyond.domain.media_selection import is_earth_moon_query, broader_visual_queries
from drift_beyond.rendering.settings import FPS
from drift_beyond.rendering.editorial import SentenceCue, STYLE_VERSION, TRANSITION_SECONDS, footage_plan, archive_label, sentence_cues, text_card
from drift_beyond.rendering.ocean_diagrams import draw_ocean_diagram

WIDTH = 1280
HEIGHT = 720
VISUAL_STYLE_VERSION = STYLE_VERSION


def _load_font(size: int, bold: bool = True) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidates = (
        ("C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        if bold
        else ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    )
    for fp in candidates:
        if Path(fp).is_file():
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def _clean_episode_title(raw_title: str) -> str:
    title = re.sub(r"\s*\([^)]*documentary[^)]*\)\s*$", "", raw_title, flags=re.IGNORECASE).strip()
    return title or raw_title.strip()


def create_watermark_png(work_dir: Path) -> Path:
    wm_png = work_dir / "sleep_watermark.png"
    wm = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    wdraw = ImageDraw.Draw(wm)
    wfont = _load_font(20, bold=True)
    wtext = "DRIFT BEYOND"
    wbbox = wdraw.textbbox((0, 0), wtext, font=wfont)
    wx = WIDTH - (wbbox[2] - wbbox[0]) - 36
    wdraw.text((wx, 28), wtext, font=wfont, fill=(210, 225, 248, 130))
    wm.save(wm_png, "PNG")
    return wm_png


def create_part_visual_loop(
    ffmpeg_exe: str,
    media_path: Path,
    resolved_type: str,
    mascot_mov: Path,
    wm_png: Path,
    overlay_png: Path,
    out_mp4: Path,
    duration: float = 16.0,
    *,
    chapter_opening: bool = True,
    archive_caption: str = "ARCHIVE IMAGE",
    text_cues: list[SentenceCue] | None = None,
    illustration_caption: str | None = None,
    video_credit: str | None = None,
    playback_rate: float = 1.0,
    limit_bitrate: bool = False,
) -> Path:
    """Render forward footage or an uncropped, stationary archive photo."""
    if resolved_type == "video":
        source_duration = get_media_duration(ffmpeg_exe, media_path) / playback_rate
        if source_duration + 1 / FPS < duration:
            raise RuntimeError(f"Footage {media_path.name} is shorter than the {duration:.2f}s shot; looping is disabled")
        bg_chain = (
            f"[0:v]setpts=(PTS-STARTPTS)/{playback_rate:g},trim=duration={duration},"
            f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS},"
            f"tpad=stop_mode=clone:stop=2,trim=duration={duration},"
            "eq=brightness=-0.08:contrast=1.0:saturation=0.95[bg]"
        )
        input_args = ["-i", str(media_path)]
    else:
        bg_chain = (
            f"[0:v]scale={WIDTH - 88}:{HEIGHT - 150}:force_original_aspect_ratio=decrease,"
            f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:36,setsar=1,fps={FPS},"
            "eq=brightness=-0.08:contrast=1.0:saturation=0.95[bg]"
        )
        input_args = ["-loop", "1", "-framerate", str(FPS), "-i", str(media_path)]

    # A brief fade through black keeps each shot's duration and narration intact.
    fade = min(TRANSITION_SECONDS, duration / 4)
    bg_chain = bg_chain.replace("[bg]", f",fade=t=in:d={fade:.4f},fade=t=out:st={duration-fade:.4f}:d={fade:.4f}[bg]")
    title_end = min(6.0, duration - fade)
    title_fade = max(fade, title_end - 0.5)
    graph = [bg_chain]
    current = "[bg]"
    overlay_inputs = ["-loop", "1", "-i", str(wm_png)]
    if chapter_opening:
        overlay_inputs.extend(["-stream_loop", "-1", "-i", str(mascot_mov),
                               "-loop", "1", "-i", str(overlay_png)])
        graph.extend([
            f"[2:v]fps={FPS},scale=100:-1,colorchannelmixer=aa=0.45,fade=t=in:d=0.5:alpha=1,fade=t=out:st={title_fade:.4f}:d=0.5:alpha=1[mas]",
            f"{current}[mas]overlay=W-w-22:H-h-20:shortest=1:enable='lt(t,{title_end:.4f})'[vmas]",
        ])
        current = "[vmas]"
    graph.append(f"{current}[1:v]overlay=0:0:shortest=1[vwm]")
    current = "[vwm]"
    if chapter_opening:
        graph.extend([
            f"[3:v]format=rgba,fade=t=in:d=0.5:alpha=1,fade=t=out:st={title_fade:.4f}:d=0.5:alpha=1[title]",
            f"{current}[title]overlay=x=0:y='6*(1-min(t/0.6,1))':shortest=1:enable='lt(t,{title_end:.4f})'[vt]",
        ])
        current = "[vt]"
    extra_inputs = []
    next_input = 4 if chapter_opening else 2
    label_text = illustration_caption or (video_credit if resolved_type == "video" else archive_caption)
    if illustration_caption and video_credit:
        label_text = f"{video_credit} / {illustration_caption}"
    if label_text:
        label = archive_label(out_mp4.with_suffix(".archive.png"), label_text)
        extra_inputs.extend(["-loop", "1", "-i", str(label)])
        graph.append(f"{current}[{next_input}:v]overlay=0:0:shortest=1[archive]")
        current = "[archive]"
        next_input += 1
    for index, cue in enumerate(text_cues or []):
        start, end = max(0.0, cue["start"]), min(duration, cue["end"])
        if end - start < 1.0:
            continue
        png = text_card(cue["text"], out_mp4.with_suffix(f".cue{index}.png"))
        extra_inputs.extend(["-loop", "1", "-i", str(png)])
        graph.extend([
            f"[{next_input}:v]format=rgba,fade=t=in:st={start:.4f}:d=0.4:alpha=1,fade=t=out:st={max(start,end-0.4):.4f}:d=0.4:alpha=1[cue{index}]",
            f"{current}[cue{index}]overlay=x=0:y='4*(1-min(max((t-{start:.4f})/0.5,0),1))':shortest=1:enable='between(t,{start:.4f},{end:.4f})'[vc{index}]",
        ])
        current = f"[vc{index}]"
        next_input += 1
    bitrate_args = ["-maxrate", "1800k", "-bufsize", "3600k"] if limit_bitrate else []
    run_cmd([
        ffmpeg_exe, "-y",
        *input_args,
        *overlay_inputs,
        *extra_inputs,
        "-filter_complex",
        ";".join(graph),
        "-map", current,
        "-t", f"{duration:.2f}",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", str(FPS), "-crf", "24", "-pix_fmt", "yuv420p",
        *bitrate_args,
        str(out_mp4),
    ])
    return out_mp4


def create_part_overlay_png(part_num: int, total_parts: int, title: str, next_title: str | None, out_png: Path) -> Path:
    """Create a dim, eye-friendly top-left status card showing which part is currently playing."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_lbl = _load_font(15, bold=True)
    font_title = _load_font(21, bold=True)
    font_next = _load_font(14, bold=False)

    disp_title = title if len(title) <= 58 else title[:55].rstrip() + "..."
    lbl_text = f"NOW PLAYING  •  PART {part_num}/{total_parts}"
    next_text = f"Up next: {next_title[:52].rstrip() + ('...' if len(next_title) > 52 else '')}" if next_title else "Sleep Mode • Eye-Friendly Dark Screen"

    b1 = draw.textbbox((0, 0), lbl_text, font=font_lbl)
    b2 = draw.textbbox((0, 0), disp_title, font=font_title)
    b3 = draw.textbbox((0, 0), next_text, font=font_next)
    box_w = min(WIDTH - 120, max(b1[2] - b1[0], b2[2] - b2[0], b3[2] - b3[0]) + 44)
    box_h = 92

    x0, y0 = 32, 26
    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=10,
        fill=(6, 11, 22, 165),
        outline=(75, 115, 170, 90),
        width=1,
    )
    draw.rounded_rectangle([x0 + 8, y0 + 12, x0 + 12, y0 + box_h - 12], radius=2, fill=(100, 165, 235, 150))
    draw.text((x0 + 22, y0 + 11), lbl_text, font=font_lbl, fill=(125, 175, 230, 185))
    draw.text((x0 + 22, y0 + 34), disp_title, font=font_title, fill=(205, 220, 240, 200))
    draw.text((x0 + 22, y0 + 64), next_text, font=font_next, fill=(135, 155, 185, 160))

    img.save(out_png, "PNG")
    return out_png


def build_sleep_3h(
    out_mp4: Path,
    hours: float = 3.0,
    sources: list[Path] | None = None,
    title: str | None = None,
    *,
    resume: bool = False,
) -> Path:
    base = PROJECT_ROOT
    if not math.isfinite(hours) or hours <= 1 / 3600:
        raise ValueError("Sleep renders must be longer than one second")
    if not sources:
        raise ValueError("Provide fresh unpublished scripts with --source; recycling published narrations is disabled.")
    published = load_published_titles(base / "queue" / "published_history.json")
    raw_episodes = [load_episode(source) for source in sources]
    for source, episode in zip(sources, raw_episodes, strict=True):
        if str(episode.get("title", "")).strip().lower() in published or "done" in source.parts:
            raise ValueError(f"Published narration cannot be reused: {source.name}")
        issues = check_episode_uniqueness(source, base / "queue")
        if issues:
            raise ValueError("Repeated sleep documentary content: " + "; ".join(issues))
    source_hash = hashlib.sha256()
    for source in sources:
        source_hash.update(hashlib.sha256(source.read_bytes()).digest())
    work = base / "work" / "sleep_3h" / f"{out_mp4.stem}_{source_hash.hexdigest()[:16]}"
    cache_dir = base / "assets_cache"
    work.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    target_dur = hours * 3600.0
    # Collect episode audio parts until we cover target_dur (reusing from start if needed)
    episodes: list[tuple[str, str, list[str]]] = [
        (
            _clean_episode_title(d.get("title", f"Episode {i}")),
            next(
                (sc.get("visual_query") or sc["query"] for sc in d.get("scenes", [])
                 if not sc.get("is_outro") and (sc.get("visual_query") or sc.get("query"))),
                "deep space nebula",
            ),
            [sc["narration"] for sc in d.get("scenes", []) if sc.get("narration")],
        )
        for i, d in enumerate(raw_episodes, start=1)
    ]
    episodes = [(t, q, n) for t, q, n in episodes if n]
    if not episodes:
        raise RuntimeError("No episode narrations found in the selected sources.")

    # Synthesize each unique episode voice track once
    ep_voices: list[tuple[str, str, Path, float]] = []
    total_unique_dur = 0.0
    for idx, (ep_title, part_query, narrations) in enumerate(episodes, start=1):
        print(f"[TTS {idx}/{len(episodes)}] {ep_title} ({len(narrations)} scenes)")
        speech_mp3s: list[Path] = []
        for s_idx, text in enumerate(narrations, start=1):
            mp3 = work / f"ep{idx:02d}_s{s_idx:03d}.mp3"
            srt = work / f"ep{idx:02d}_s{s_idx:03d}.srt"
            if not mp3.is_file() or mp3.stat().st_size == 0 or not srt.is_file():
                asyncio.run(synthesize_tts(text, "en-US-AndrewNeural", "-13%", mp3, srt))
            speech_mp3s.append(mp3)

        concat_txt = work / f"ep{idx:02d}_audio.txt"
        concat_txt.write_text("\n".join(f"file '{p.name}'" for p in speech_mp3s), encoding="utf-8")
        ep_voice = work / f"ep{idx:02d}_voice.mp3"
        run_cmd([ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(ep_voice)])
        dur = get_media_duration(ffmpeg_exe, ep_voice)
        ep_voices.append((ep_title, part_query, ep_voice, dur))
        total_unique_dur += dur
        if total_unique_dur >= target_dur:
            break

    if total_unique_dur < target_dur - 1.0:
        raise ValueError("Fresh narration is shorter than the requested duration; audio repetition is disabled.")
    # Build scheduled playlist covering target_dur without repeating narration.
    scheduled: list[tuple[str, str, Path, float]] = []
    acc_dur = 0.0
    ep_cursor = 0
    while acc_dur < target_dur - 1.0:
        ep_title, part_query, ep_voice, dur = ep_voices[ep_cursor]
        remaining = target_dur - acc_dur
        use_dur = min(dur, remaining)
        scheduled.append((ep_title, part_query, ep_voice, use_dur))
        acc_dur += use_dur
        ep_cursor += 1

    chapters_meta, thumb_bg_frame = _render_scheduled_parts(ffmpeg_exe, scheduled, work, cache_dir, out_mp4, resume=resume)
    total_parts = len(scheduled)

    week_tag = datetime.now(timezone.utc).strftime("%Y-W%W")
    video_title = title or f"{int(hours)} Hours of Calm Space & Deep Sea Documentaries for Deep Sleep (Dark Screen • {week_tag})"
    meta = out_mp4.with_name(f"{out_mp4.stem}_youtube_meta.txt")
    meta.write_text(
        f"TITLE:\n{video_title}\n\n"
        "DESCRIPTION:\nDrift into deep sleep with 3 hours of calm space and deep-sea documentaries on an eye-friendly animated dark screen designed for dark bedrooms.\n\n"
        "CHAPTERS:\n" + "\n".join(chapters_meta) + "\n\n"
        "TAGS:\nsleep documentary, black screen space documentary, space for sleep, deep sea sleep, astronomy sleep, drift beyond\n",
        encoding="utf-8",
    )

    thumb = out_mp4.with_name(f"{out_mp4.stem}_thumbnail.jpg")
    create_sleep_thumbnail(thumb, thumb_bg_frame, hours, total_parts)
    print(f"Created {hours}h Animated Sleep Video ({total_parts} parts) -> {out_mp4}")
    return out_mp4


def create_sleep_thumbnail(thumb: Path, thumb_bg_frame: Path | None, hours: float, total_parts: int) -> None:
    if thumb_bg_frame and thumb_bg_frame.is_file():
        timg = Image.open(thumb_bg_frame).convert("RGB").resize((WIDTH, HEIGHT))
        # Darken slightly for crisp typography
        timg = Image.blend(timg, Image.new("RGB", (WIDTH, HEIGHT), (4, 8, 18)), 0.45)
    else:
        timg = Image.new("RGB", (WIDTH, HEIGHT), (3, 6, 16))
    tdraw = ImageDraw.Draw(timg)
    rng = random.Random(99)
    for _ in range(180):
        x, y, b = rng.randint(0, WIDTH - 1), rng.randint(0, HEIGHT - 1), rng.randint(50, 140)
        tdraw.point((x, y), fill=(b, b, min(170, b + 25)))
    font_big = _load_font(72, bold=True)
    font_sub = _load_font(30, bold=True)
    font_tag = _load_font(24, bold=True)
    tdraw.text((80, 140), "DRIFT BEYOND • SLEEP EDITION", font=font_tag, fill=(130, 185, 255))
    tdraw.text((80, 210), f"{int(hours)} HOURS", font=font_big, fill=(255, 208, 70))
    tdraw.text((80, 295), "DARK SCREEN SLEEP", font=font_big, fill=(245, 248, 255))
    tdraw.text((80, 395), f"{total_parts} Documentary Chapters • Eye-Friendly Animated Night Sky", font=font_sub, fill=(165, 210, 255))
    timg.save(thumb, "JPEG", quality=92)


def _render_scheduled_parts(
    ffmpeg_exe: str,
    scheduled: list[tuple[str, str, Path, float]],
    work: Path,
    cache_dir: Path,
    out_mp4: Path,
    visual_seconds: float = 16.0,
    resume: bool = False,
    cues_by_part: dict[int, list[SentenceCue]] | None = None,
    context_queries_by_part: dict[int, list[str]] | None = None,
    limit_bitrate: bool = False,
    extended_archive: bool = False,
    write_history: bool = True,
    original_diagram: tuple[int, str] | None = None,
    planned_noaa: dict[str, tuple[dict, ...]] | None = None,
    reserved_elsewhere: set[str] | None = None,
) -> tuple[list[str], Path | None]:
    """Render a montage of distinct visuals for each narrated part."""
    if visual_seconds <= 0:
        raise ValueError("Visual duration must be positive.")
    mascot_mov = ensure_space_mascot(ffmpeg_exe, cache_dir, theme="space")
    wm_png = create_watermark_png(work)
    max_part_dur = max(d for _, _, _, d in scheduled)
    ambient_wav = generate_space_ambient(work / "ambient.wav", max_part_dur + 2.0)

    part_mp4s: list[Path] = []
    chapters_meta: list[str] = []
    current_offset = 0.0
    total_parts = len(scheduled)
    used_media_ids: set[str] = set(reserved_elsewhere or ())
    thumb_bg_frame: Path | None = None
    manifest: list[dict] = []
    manifest_path = out_mp4.with_suffix(".visuals.json")
    previous = json.loads(manifest_path.read_text(encoding="utf-8")) if resume and manifest_path.exists() else []
    used_media_ids.update(f"file:{entry['source']}" for entry in previous)
    previous = {(entry["part"], entry["visual"]): entry for entry in previous}

    for p_idx, (ep_title, part_query, ep_voice, use_dur) in enumerate(scheduled, start=1):
        next_title = scheduled[p_idx][0] if p_idx < total_parts else None
        chapters_meta.append(f"{format_yt_timestamp(current_offset)} Part {p_idx}: {ep_title}")

        overlay_png = create_part_overlay_png(p_idx, total_parts, ep_title, next_title, work / f"part_ov_{p_idx:02d}.png")
        visual_clips: list[Path] = []
        part_media: set[Path] = set()
        exhausted_queries: set[tuple[str, str, float, int]] = set()
        plan: list[tuple[str, int]] = []
        boundary = 0.0
        for kind, seconds in footage_plan(use_dur, visual_seconds, extended_archive=extended_archive):
            frames = round((boundary + seconds) * FPS) - round(boundary * FPS)
            plan.append((kind, frames))
            boundary += seconds
        explicit_context = (context_queries_by_part or {}).get(p_idx, [])
        queries = list(dict.fromkeys([
            part_query, *explicit_context,
            *(broader for query in (part_query, *explicit_context) for broader in broader_visual_queries(query)),
        ]))
        context_queries = queries[1:]
        lunar = is_earth_moon_query(part_query)
        if lunar:
            queries.extend(["Apollo Moon", "lunar surface", "Moon geology"])
        visual_idx, start_frame = 1, 0
        while visual_idx <= len(plan):
            prior = previous.get((p_idx, visual_idx))
            visual_clip = work / f"part_{p_idx:02d}_visual_{visual_idx:02d}.mp4"
            planned_type, frames = plan[visual_idx - 1]
            require_video = planned_type == "video"
            if (extended_archive and require_video and prior
                    and prior.get("start_frame") == start_frame and prior.get("media_type") == "video"):
                prior_frames = round(prior["duration"] * FPS)
                if 0 < prior_frames < frames:
                    plan[visual_idx - 1:visual_idx] = [("video", prior_frames), ("video", frames - prior_frames)]
                    frames = prior_frames
            shot_duration = frames / FPS
            if (prior and prior.get("style_version") == VISUAL_STYLE_VERSION
                    and prior.get("media_type") == planned_type
                    and (not extended_archive or (prior.get("start_frame") == start_frame and prior.get("source_url")
                                                  and prior.get("license")))
                    and abs(prior["duration"] - shot_duration) < 0.01 and visual_clip.is_file()):
                actual = get_media_duration(ffmpeg_exe, visual_clip)
                if abs(actual - shot_duration) < 0.2:
                    visual_clips.append(visual_clip)
                    manifest.append(prior)
                    part_media.add((cache_dir / prior["source"]).resolve())
                    print(f"[Part {p_idx}/{total_parts}, visual {visual_idx}/{len(plan)}] Reusing verified render")
                    visual_idx += 1
                    start_frame += frames
                    continue
            # Preserve the footage ratio when only shorter, unused archive clips remain.
            rates = (1.0, 0.75) if require_video else (1.0,)
            original = original_diagram if p_idx == 1 and not require_video and not any(
                entry.get("provider") == "Drift Beyond" for entry in manifest) else None
            native_metadata = None
            search_order = [(1.0, "Original explanatory diagram")] if original else [
                (rate, query) for rate in rates for query in queries]
            for playback_factor, query in search_order:
                if original:
                    diagram_index, reference_url = original
                    media_path = work / f"ocean_diagram_{diagram_index:02d}.png"
                    draw_ocean_diagram(diagram_index, media_path, _load_font(42, bold=True), _load_font(22))
                    resolved_type = "image"
                    native_metadata = {"provider": "Drift Beyond", "source_id": f"the-last-light-{diagram_index:02d}",
                                       "source_url": reference_url, "license": "Original Drift Beyond graphic",
                                       "video_credit": "DRIFT BEYOND / DIAGRAM",
                                       "title": "Qualitative diagram based on the cited research"}
                    break
                query_key = (query, planned_type, playback_factor, frames if require_video else 0)
                if query_key in exhausted_queries:
                    continue
                sources = (planned_noaa or {}).get(query.casefold(), ())
                try:
                    media_path, resolved_type = fetch_nasa_media(
                        query, "video" if require_video else "image", cache_dir,
                        used_ids=used_media_ids, record_usage=True, strict=True,
                        nasa_only=lunar,
                        require_video=require_video,
                        min_duration=shot_duration * playback_factor if require_video else 0.0,
                        **({"require_source": True} if extended_archive else {}),
                        **({"planned_sources": sources} if sources and require_video else {}),
                    )
                    if resolved_type != planned_type:
                        raise RuntimeError(f"Expected {planned_type}, received {resolved_type}")
                    break
                except RuntimeError as exc:
                    print(f"No usable {planned_type} for {query!r}: {exc}")
                    exhausted_queries.add(query_key)
            else:
                if extended_archive and require_video and frames > 32 * FPS:
                    half = frames // 2
                    plan[visual_idx - 1:visual_idx] = [("video", half), ("video", frames - half)]
                    print(f"Splitting {shot_duration:.1f}s footage request for {part_query!r}")
                    continue
                raise RuntimeError(f"Unused documentary sources exhausted for {part_query!r}")
            if media_path.resolve() in part_media:
                raise RuntimeError(f"Repeated visual in Part {p_idx}: {media_path.name}")
            part_media.add(media_path.resolve())
            used_media_ids.add(f"local:{media_path.resolve()}")
            print(f"[Part {p_idx}/{total_parts}, visual {visual_idx}/{len(plan)}] "
                  f"{ep_title} ({resolved_type}: {media_path.name})")
            shot_start = start_frame / FPS
            cues: list[SentenceCue] = [{"text": cue["text"], "start": cue["start"] - shot_start, "end": cue["end"] - shot_start}
                    for cue in (cues_by_part or {}).get(p_idx, [])
                    if shot_start <= cue["start"] and cue["end"] <= shot_start + shot_duration]
            metadata = native_metadata or selected_media_source(media_path)
            illustrative = native_metadata is not None or query != part_query and query in context_queries
            illustration_caption = ("ILLUSTRATIVE FOOTAGE / " if require_video else "ILLUSTRATIVE IMAGE / ") + query.upper() if illustrative else None
            video_credit = metadata.get("video_credit")
            original_playback_rate = float(metadata.get("playback_rate", 1.0))
            playback_rate = original_playback_rate
            if playback_factor < 1.0:
                duration = get_media_duration(ffmpeg_exe, media_path) / playback_rate
                playback_rate *= min(1.0, duration / shot_duration)
                if playback_rate < original_playback_rate:
                    rate_label = f"Playback at {playback_rate:.2f}x"
                    video_credit = f"{video_credit} / {rate_label}" if video_credit else rate_label
            caption = "ARCHIVE IMAGE"
            if metadata.get("provider"):
                caption = f'{str(metadata["provider"]).upper()}  /  {metadata.get("title", "")}'
            elif metadata:
                caption = "NASA ARCHIVE  /  " + str(metadata.get("title", metadata.get("nasa_id", "")))
            create_part_visual_loop(ffmpeg_exe, media_path, resolved_type, mascot_mov, wm_png, overlay_png, visual_clip,
                                    duration=shot_duration, chapter_opening=(visual_idx == 1), archive_caption=caption, text_cues=cues,
                                    illustration_caption=illustration_caption, video_credit=video_credit,
                                    playback_rate=playback_rate, limit_bitrate=limit_bitrate)
            visual_clips.append(visual_clip)
            manifest.append({"part": p_idx, "visual": visual_idx, "query": query,
                             "source": media_path.name, "duration": shot_duration, "start_frame": start_frame,
                             "media_type": resolved_type, "style_version": VISUAL_STYLE_VERSION,
                             "illustrative": illustrative, "source_label": illustration_caption or video_credit or caption,
                             **({"credit": video_credit} if video_credit else {}),
                             **{key: metadata[key] for key in ("provider", "source_url", "source_id", "license", "license_url",
                                                               "retrieved_at")
                                if metadata.get(key)},
                             **({"playback_rate": playback_rate} if playback_rate != 1.0 else {})})
            atomic_json(manifest_path, manifest)
            visual_idx += 1
            start_frame += frames
        visual_list = work / f"part_{p_idx:02d}_visuals.txt"
        visual_list.write_text("\n".join(f"file '{p.name}'" for p in visual_clips), encoding="utf-8")
        if thumb_bg_frame is None:
            thumb_bg_frame = work / "thumb_bg.jpg"
            run_cmd([ffmpeg_exe, "-y", "-ss", "2", "-f", "concat", "-safe", "0", "-i", str(visual_list),
                     "-vframes", "1", str(thumb_bg_frame)])

        part_mixed = work / f"part_mixed_{p_idx:02d}.m4a"
        run_cmd([
            ffmpeg_exe, "-y",
            "-i", str(ep_voice),
            "-i", str(ambient_wav),
            "-t", f"{use_dur:.2f}",
            "-filter_complex", "[1:a]volume=0.16[amb];[0:a][amb]amix=inputs=2:duration=first[aout]",
            "-map", "[aout]", "-c:a", "aac", "-b:a", "128k",
            str(part_mixed),
        ])

        part_full = work / f"part_full_{p_idx:02d}.mp4"
        run_cmd([
            ffmpeg_exe, "-y",
            "-f", "concat", "-safe", "0", "-i", str(visual_list),
            "-i", str(part_mixed),
            "-t", f"{use_dur:.2f}",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "copy",
            str(part_full),
        ])
        part_mp4s.append(part_full)
        current_offset += use_dur

    concat_list = work / "parts_concat.txt"
    concat_list.write_text("\n".join(f"file '{p.name}'" for p in part_mp4s), encoding="utf-8")
    run_cmd([ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(out_mp4)])
    atomic_json(manifest_path, manifest)
    if write_history:
        atomic_json(PROJECT_ROOT / "queue" / "media_history" / f"{out_mp4.stem}.json", manifest)
    return chapters_meta, thumb_bg_frame


def build_long_from_episode(ep_path: Path, out_mp4: Path, *, resume: bool = False, write_history: bool = True) -> Path:
    """Build an animated dark-screen documentary from one multi-chapter episode."""
    base_dir = PROJECT_ROOT
    data = load_episode(ep_path)
    slug = ep_path.stem
    work = base_dir / "work" / f"long_{slug}"
    cache_dir = base_dir / "assets_cache"
    work.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    voice_name = data.get("voice", "en-US-AndrewNeural")
    scenes = [sc for sc in data.get("scenes", []) if sc.get("narration")]
    if not scenes:
        raise RuntimeError(f"No narration scenes found in {ep_path}")

    scheduled: list[tuple[str, str, Path, float]] = []
    for idx, sc in enumerate(scenes, start=1):
        ch_title = _clean_episode_title(sc.get("chapter_title") or sc.get("subtitle_text") or f"Chapter {idx}")
        part_query = sc.get("visual_query") or sc.get("query") or "deep space nebula"
        mp3 = work / f"ch_{idx:02d}.mp3"
        srt = work / f"ch_{idx:02d}.srt"
        if not mp3.is_file() or mp3.stat().st_size == 0 or not srt.is_file() or srt.stat().st_size == 0:
            print(f"[TTS {idx}/{len(scenes)}] {ch_title} ({len(sc['narration'].split())} words)")
            asyncio.run(synthesize_tts(sc["narration"], voice_name, "-13%", mp3, srt))
        dur = get_media_duration(ffmpeg_exe, mp3)
        scheduled.append((ch_title, part_query, mp3, dur))

    total_seconds = sum(duration for _, _, _, duration in scheduled)
    extended = data.get("extended_runtime", False)
    if extended and not 3 * 3600 <= total_seconds <= 5 * 3600:
        raise ValueError(f"Extended documentary needs 3–5 hours of narration; got {total_seconds / 60:.1f} minutes.")

    cues_by_part = {}
    elapsed = 0.0
    for idx, (_, _, _, duration) in enumerate(scheduled, start=1):
        # The listening/sleep portion stays quiet: no statistic animations after minute three.
        cues_by_part[idx] = sentence_cues(work / f"ch_{idx:02d}.srt", before=max(0.0, 180.0 - elapsed))
        elapsed += duration
    context_queries_by_part = {}
    for idx, scene in enumerate(scenes, start=1):
        queries = scene.get("context_visual_queries", [])
        if not isinstance(queries, list) or any(not isinstance(q, str) or not q.strip() for q in queries):
            raise ValueError("context_visual_queries must contain non-empty search strings")
        context_queries_by_part[idx] = [q.strip() for q in queries]
    last_light = data.get("series") == "the_last_light"
    episode_number = re.search(r"_the_last_light_(\d\d)_", slug) if last_light else None
    original_diagram = (int(episode_number[1]), data["source_links"][0]) if episode_number else None
    planned: dict[str, list[dict]] = defaultdict(list)
    reserved_elsewhere = set()
    plan_path = base_dir / "planning" / "the_last_light_2027_01_footage.json"
    if episode_number and plan_path.is_file():
        for item in json.loads(plan_path.read_text(encoding="utf-8"))["episodes"]:
            for clip in [*item["long_candidates"], *item["split_candidates"]]:
                if item["episode"] == int(episode_number[1]):
                    planned[clip["query"].casefold()].append(clip)
                else:
                    reserved_elsewhere.add(clip["source_id"])
    chapters_meta, _ = _render_scheduled_parts(ffmpeg_exe, scheduled, work, cache_dir, out_mp4, resume=resume, cues_by_part=cues_by_part,
                                             context_queries_by_part=context_queries_by_part, limit_bitrate=extended,
                                             extended_archive=last_light, write_history=write_history,
                                             original_diagram=original_diagram,
                                             planned_noaa={q: tuple(clips) for q, clips in planned.items()},
                                             reserved_elsewhere=reserved_elsewhere)
    if extended:
        total_seconds = get_media_duration(ffmpeg_exe, out_mp4)
        if not 3 * 3600 <= total_seconds <= 5 * 3600:
            raise RuntimeError(f"Extended documentary must render to 3–5 hours; got {total_seconds / 60:.1f} minutes.")

    title = str(data.get("title", slug)).strip()[:100]
    desc = str(data.get("description", f"Drift into deep sleep with {title}.")).strip()
    if sources := data.get("source_links"):
        desc += "\n\nFurther reading\n" + "\n".join(sources)
    manifest_path = out_mp4.with_suffix(".visuals.json")
    if manifest_path.is_file():
        visuals = json.loads(manifest_path.read_text(encoding="utf-8"))
        if any(str(visual.get("license", "")).startswith("CC BY ") for visual in visuals):
            desc += "\n\nCreative Commons archival material is excerpted and credited on screen."
        if write_history and (repository := os.getenv("GITHUB_REPOSITORY")):
            desc += f"\nSource entries: https://github.com/{repository}/blob/main/queue/media_history/{quote(out_mp4.stem)}.json"
    tags = ", ".join(data.get("tags", ["space documentary", "sleep documentary", "drift beyond"]))
    meta = out_mp4.with_name(f"{out_mp4.stem}_youtube_meta.txt")
    meta.write_text(
        f"TITLE:\n{title}\n\nDESCRIPTION:\n{desc}\n\nCHAPTERS:\n" + "\n".join(chapters_meta) + f"\n\nTAGS:\n{tags}\n",
        encoding="utf-8",
    )
    generate_thumbnail(ep_path, out_mp4.parent, cache_dir=cache_dir)
    gen_thumb = out_mp4.parent / f"{ep_path.stem}_thumbnail.jpg"
    target_thumb = out_mp4.with_name(f"{out_mp4.stem}_thumbnail.jpg")
    if gen_thumb.is_file() and gen_thumb != target_thumb:
        shutil.move(str(gen_thumb), str(target_thumb))
    thumb_source = gen_thumb.with_suffix(".source.json")
    if thumb_source.is_file():
        target_source = target_thumb.with_suffix(".source.json")
        if thumb_source != target_source:
            thumb_source.replace(target_source)
        if write_history:
            atomic_json(PROJECT_ROOT / "queue" / "media_history" / f"{out_mp4.stem}.thumbnail.json",
                        json.loads(target_source.read_text(encoding="utf-8")))

    total_mins = total_seconds / 60.0
    print(f"Created {total_mins:.1f}m Long Documentary ({len(scheduled)} chapters) -> {out_mp4}")
    return out_mp4


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a 1-3h animated Black Screen Space Sleep video.")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "output" / "sleep_3h_black_screen.mp4")
    parser.add_argument("--hours", type=float, default=3.0)
    source_group = parser.add_mutually_exclusive_group()
    source_group.add_argument("--episode", type=Path, help="Optional single multi-chapter episode JSON to render.")
    source_group.add_argument("--source", type=Path, action="append", help="Episode JSON to include in the compilation, in order. Repeat for multiple episodes.")
    parser.add_argument("--title", help="Optional title for the sleep compilation.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not math.isfinite(args.hours) or args.hours <= 1 / 3600:
        parser.error("--hours must represent more than one second")
    if args.dry_run:
        for path in ([args.episode] if args.episode else args.source or []):
            load_episode(path)
        if not (args.episode or args.source):
            parser.error("provide --episode or --source")
        print(f"Dry run: would render {args.out}")
        return
    if args.episode:
        build_long_from_episode(args.episode, args.out)
    else:
        build_sleep_3h(args.out, hours=args.hours, sources=args.source, title=args.title)


if __name__ == "__main__":
    main()
