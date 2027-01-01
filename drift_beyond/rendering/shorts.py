"""Generate vertical 9:16 (1080x1920) YouTube Shorts from any episode JSON."""

from __future__ import annotations
from drift_beyond.domain.schemas import load_episode
from drift_beyond.paths import PROJECT_ROOT


import argparse
import asyncio
import json
import re
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from drift_beyond.rendering.ambient import generate_space_ambient
from drift_beyond.rendering.settings import FPS, SCENE_PAUSE_SEC
from drift_beyond.infrastructure.publishing import file_hash
from drift_beyond.infrastructure.ffmpeg import get_media_duration, run_cmd
from drift_beyond.infrastructure.speech import synthesize_tts
from drift_beyond.domain.subtitles import shift_srt_entries
from drift_beyond.rendering.mascot import detect_mascot_theme, ensure_space_mascot
from drift_beyond.infrastructure.media import fetch_nasa_media, load_used_nasa_ids, selected_media_source
from drift_beyond.infrastructure.runtime_state import atomic_json
from drift_beyond.domain.media_selection import broader_visual_queries

SHORT_W = 1080
SHORT_H = 1920


def create_short_hook_overlay(hook_text: str, channel_name: str, out_png: Path) -> Path:
    """Create a 1080x1920 transparent overlay with top hook banner and channel tag."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (SHORT_W, SHORT_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_title: ImageFont.ImageFont | ImageFont.FreeTypeFont | None = None
    font_brand: ImageFont.ImageFont | ImageFont.FreeTypeFont | None = None
    for candidate in (
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(candidate).is_file():
            font_title = ImageFont.truetype(candidate, 46)
            font_brand = ImageFont.truetype(candidate, 26)
            break
    if font_title is None:
        font_title = ImageFont.load_default()
        font_brand = ImageFont.load_default()

    # Channel watermark near top
    if channel_name:
        brand = channel_name.upper()
        bb = draw.textbbox((0, 0), brand, font=font_brand)
        bw = bb[2] - bb[0]
        draw.text(((SHORT_W - bw) // 2, 110), brand, font=font_brand, fill=(210, 230, 255, 175))

    # Wrap hook text into max 2 lines
    words = hook_text.upper().split()
    lines: list[str] = []
    cur = ""
    for w in words:
        test = f"{cur} {w}".strip()
        tb = draw.textbbox((0, 0), test, font=font_title)
        if tb[2] - tb[0] <= SHORT_W - 140:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:2]

    y = 175.0
    for line in lines:
        tb = draw.textbbox((0, 0), line, font=font_title)
        lw, lh = tb[2] - tb[0], tb[3] - tb[1]
        pad_x, pad_y = 26, 12
        x0 = (SHORT_W - lw) // 2 - pad_x
        draw.rounded_rectangle(
            [x0, y, x0 + lw + pad_x * 2, y + lh + pad_y * 2],
            radius=12,
            fill=(10, 14, 26, 195),
            outline=(110, 175, 255, 140),
            width=2,
        )
        draw.text((x0 + pad_x, y + pad_y - 2), line, font=font_title, fill=(245, 248, 255, 250))
        y += lh + pad_y * 2 + 12

    img.save(out_png, "PNG")
    return out_png


def render_short_scene(
    ffmpeg_exe: str,
    media: list[tuple[Path, str]],
    audio_path: Path,
    mascot_mov: Path | None,
    hook_png: Path,
    duration: float,
    out_mp4: Path,
) -> None:
    """Render 1080x1920 Short using blurred full-height background + uncropped 16:9 center frame."""
    frames = max(len(media), round(duration * FPS))
    frames_per_shot, extra_frames = divmod(frames, len(media))
    fade_out_start = max(0.0, duration - 0.35)
    fg_w, fg_h = 1080, 608  # Exact 16:9 fit inside 1080px width
    fg_y = 500

    input_args: list[str] = []
    chains: list[str] = []
    shots: list[str] = []
    for index, (media_path, media_type) in enumerate(media):
        shot_frames = frames_per_shot + (index < extra_frames)
        if media_type == "video":
            input_args.extend(["-stream_loop", "-1", "-i", str(media_path)])
            foreground = (
                f"scale={fg_w}:{fg_h}:force_original_aspect_ratio=decrease,"
                f"pad={fg_w}:{fg_h}:(ow-iw)/2:(oh-ih)/2:black"
            )
        else:
            input_args.extend(["-loop", "1", "-framerate", str(FPS), "-i", str(media_path)])
            foreground = (
                "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
                "zoompan=z='min(zoom+0.0008,1.18)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={shot_frames}:s={fg_w}x{fg_h}:fps={FPS}"
            )
        shot = f"[shot{index}]"
        chains.extend([
            f"[{index}:v]setpts=PTS-STARTPTS,fps={FPS},split=2[bg_in{index}][fg_in{index}]",
            f"[bg_in{index}]scale={SHORT_W}:{SHORT_H}:force_original_aspect_ratio=increase,"
            f"crop={SHORT_W}:{SHORT_H},gblur=sigma=28,eq=brightness=-0.22[bg{index}]",
            f"[fg_in{index}]{foreground}[fg{index}]",
            f"[bg{index}][fg{index}]overlay=0:{fg_y},trim=end_frame={shot_frames},setsar=1{shot}",
        ])
        shots.append(shot)

    base_video = shots[0]
    if len(shots) > 1:
        base_video = "[vshots]"
        chains.append(f"{''.join(shots)}concat=n={len(shots)}:v=1:a=0{base_video}")
    audio_index = len(media)
    hook_index = audio_index + 1
    input_args.extend(["-i", str(audio_path), "-loop", "1", "-i", str(hook_png)])
    chains.append(f"{base_video}fade=t=out:st={fade_out_start:.2f}:d=0.30[vbase]")
    chains.append(f"[vbase][{hook_index}:v]overlay=0:0:shortest=1[vhook]")
    current_v = "[vhook]"

    if mascot_mov is not None:
        input_args.extend(["-stream_loop", "-1", "-i", str(mascot_mov)])
        chains.append(f"[{hook_index + 1}:v]scale=175:175[mas_sm]")
        chains.append(f"{current_v}[mas_sm]overlay=W-w-36:{fg_y + fg_h + 24}:shortest=1[vmas]")
        current_v = "[vmas]"

    chains.append(f"[{audio_index}:a]apad=pad_dur={SCENE_PAUSE_SEC}[aout]")
    run_cmd([
        ffmpeg_exe, "-y",
        *input_args,
        "-filter_complex", ";".join(chains),
        "-map", current_v,
        "-map", "[aout]",
        "-t", f"{duration:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        str(out_mp4),
    ])


def build_short(
    episode_path: Path,
    out_dir: Path,
    max_seconds: float = 55.0,
    part: int = 1,
) -> Path:
    data = load_episode(episode_path)
    last_light = data.get("series") == "the_last_light"
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", episode_path.stem).strip("_")
    channel_name = str(data.get("channel_name", "Drift Beyond")).strip()
    voice = data.get("voice", "en-US-AndrewNeural")
    rate = data.get("rate", "-4%")
    ambient_vol = float(data.get("ambient_volume", 0.12))
    use_mascot = bool(data.get("mascot", True))

    all_scenes = data["scenes"]
    short_clips = data.get("short_clips", [])
    video_title = data["title"].split("(")[0].strip()
    short_title = None
    description = data.get("description", "")
    if 1 <= part <= len(short_clips):
        clip = short_clips[part - 1]
        hook_title = clip["hook"]
        short_title = re.sub(r"\s*#shorts\s*$", "", clip["title"], flags=re.IGNORECASE)
        query = clip.get("visual_query") or clip.get("query") or all_scenes[0].get("query") or "deep space"
        midpoint = len(all_scenes) // 2
        chapters = all_scenes[:midpoint] if part == 1 else all_scenes[midpoint:]
        chapter_queries = [scene.get("visual_query") or scene.get("query") for scene in [*chapters, *all_scenes]]
        queries = dict.fromkeys([query, *chapter_queries])
        selected_scenes = [{**clip, "visual_queries": [query] if last_light else [q for q in queries if q][:3]}]
        description = f'Watch "{video_title}" on {channel_name}.\n\n{description}'
    elif part == 2 and len(all_scenes) >= 4:
        start_scene_idx = len(all_scenes) // 2
        selected_scenes = all_scenes[start_scene_idx:]
        default_hook = selected_scenes[0].get("chapter", "").split(".", 1)[-1].strip() or video_title
        hook_title = data.get("short_hook_2") or default_hook
    else:
        selected_scenes = all_scenes
        hook_title = data.get("short_hook") or video_title

    suffix = f"short_{part:02d}"
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    work_dir = out_dir.parent / "work" / f"{slug}_{suffix}"
    cache_dir = (PROJECT_ROOT if last_light else out_dir.parent) / "assets_cache"
    work_dir = work_dir / file_hash(episode_path)[:16]
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    mascot_mov = ensure_space_mascot(ffmpeg_exe, cache_dir, theme=detect_mascot_theme(data)) if use_mascot else None
    hook_png = create_short_hook_overlay(hook_title, channel_name, work_dir / "hook_overlay.png")
    used_nasa_ids = load_used_nasa_ids(cache_dir / "used_nasa_ids.json")
    source_path = out_dir / f"{slug}_{suffix}.visuals.json"
    previous = json.loads(source_path.read_text(encoding="utf-8")) if source_path.is_file() else {}
    sources: dict[str, list[dict]] = {}

    clips: list[Path] = []
    srt_blocks: list[str] = []
    srt_idx = 1
    srt_last_end = 0.0
    offset = 0.0

    for idx, scene in enumerate(selected_scenes, start=1):
        mp3_path = work_dir / f"s_{idx:02d}.mp3"
        srt_path = work_dir / f"s_{idx:02d}.srt"
        if not mp3_path.is_file() or not mp3_path.stat().st_size or not srt_path.is_file() or not srt_path.stat().st_size:
            asyncio.run(synthesize_tts(scene["narration"], voice, rate, mp3_path, srt_path))
        dur = get_media_duration(ffmpeg_exe, mp3_path) + SCENE_PAUSE_SEC

        if offset + dur > max_seconds and clips:
            break

        clip_path = work_dir / f"s_{idx:02d}.mp4"
        source_key = str(idx)
        if not clip_path.is_file() or not clip_path.stat().st_size or (last_light and source_key not in previous):
            media = []
            scene_sources = []
            illustrative = False
            for query in (scene.get("visual_queries") or [scene.get("visual_query") or scene.get("query") or "deep space"]):
                candidates = dict.fromkeys([query, *scene.get("context_visual_queries", []), *broader_visual_queries(query)])
                for candidate in candidates:
                    try:
                        source_options = {"require_source": True, "require_video": True, "min_duration": dur} if last_light else {}
                        visual = fetch_nasa_media(candidate, scene.get("media_type", "video"), cache_dir,
                                                  used_ids=used_nasa_ids, strict=True, **source_options)
                        media.append(visual)
                        scene_sources.append({"source": visual[0].name, "media_type": visual[1], "query": candidate,
                                              "illustrative": candidate != query, **selected_media_source(visual[0])})
                        illustrative = illustrative or candidate != query
                        break
                    except RuntimeError as exc:
                        print(f"Short visual search {candidate!r}: {exc}")
                else:
                    raise RuntimeError(f"Unused Short sources exhausted for {query!r}")
            scene_hook = hook_png
            if illustrative:
                scene_hook = work_dir / f"hook_overlay_{idx:02d}.png"
                with Image.open(hook_png) as overlay:
                    ImageDraw.Draw(overlay).text((48, 1130), "ILLUSTRATIVE VISUALS", fill=(210, 230, 255, 230),
                                                 font=ImageFont.load_default(size=24))
                    overlay.save(scene_hook)
            media = list(dict.fromkeys(media))
            print(f"[Short {part}, scene {idx}] Visuals: {', '.join(path.name for path, _ in media)}")
            temp_clip = clip_path.with_suffix(".tmp.mp4")
            render_short_scene(
                ffmpeg_exe=ffmpeg_exe,
                media=media,
                audio_path=mp3_path,
                mascot_mov=mascot_mov,
                hook_png=scene_hook,
                duration=dur,
                out_mp4=temp_clip,
            )
            temp_clip.replace(clip_path)
            previous[source_key] = scene_sources
            atomic_json(source_path, previous)
        if source_key in previous:
            sources[source_key] = previous[source_key]
        clips.append(clip_path)
        actual_dur = get_media_duration(ffmpeg_exe, clip_path)
        blocks, srt_idx, srt_last_end = shift_srt_entries(
            srt_path.read_text(encoding="utf-8"), offset, srt_idx, prev_end=srt_last_end
        )
        srt_blocks.extend(blocks)
        offset += actual_dur

    concat_list = work_dir / "concat.txt"
    concat_list.write_text("\n".join(f"file '{p.name}'" for p in clips), encoding="utf-8")
    merged_mp4 = work_dir / "merged.mp4"
    run_cmd([ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(merged_mp4)])

    short_srt = out_dir / f"{slug}_{suffix}.srt"
    short_srt.write_text("\n\n".join(srt_blocks) + "\n", encoding="utf-8")
    burn_subtitles = bool(data.get("burn_short_subtitles", False))

    ambient_wav = generate_space_ambient(work_dir / "ambient.wav", offset + 1.0)
    final_short = out_dir / f"{slug}_{suffix}.mp4"
    audio_filter = f"[1:a]volume={ambient_vol:.2f}[amb];[0:a][amb]amix=inputs=2:duration=first:dropout_transition=2[aout]"

    if burn_subtitles:
        srt_escaped = short_srt.resolve().as_posix().replace(":", "\\:")
        sub_style = "FontName=Segoe UI,FontSize=15,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BackColour=&H80000000,BorderStyle=1,Outline=2,Shadow=1,MarginV=125"
        run_cmd([
            ffmpeg_exe, "-y",
            "-i", str(merged_mp4),
            "-i", str(ambient_wav),
            "-filter_complex", f"[0:v]subtitles='{srt_escaped}':force_style='{sub_style}'[vsub];{audio_filter}",
            "-map", "[vsub]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            str(final_short),
        ])
    else:
        run_cmd([
            ffmpeg_exe, "-y",
            "-i", str(merged_mp4),
            "-i", str(ambient_wav),
            "-filter_complex", audio_filter,
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k",
            str(final_short),
        ])

    short_tags = list(dict.fromkeys([*data.get("tags", []), "shorts", "youtubeshorts"]))
    source_lines = list(dict.fromkeys(f"{entry.get('video_credit', entry.get('provider', 'Archive'))} — "
                                     f"{entry['source_url']} ({entry.get('license_url') or entry['license']})"
                                     for group in sources.values() for entry in group
                                     if entry.get("source_url") and entry.get("license")))
    if source_lines:
        description += "\n\nVisual credits (excerpts reframed for vertical video)\n" + "\n".join(source_lines)
    if last_light:
        description += "\n\nFurther reading\n" + "\n".join(data["source_links"])
    atomic_json(source_path, sources)
    meta_txt = out_dir / f"{slug}_{suffix}_youtube_meta.txt"
    meta_txt.write_text(
        f"TITLE:\n{short_title or hook_title} #shorts\n\n"
        f"DESCRIPTION:\n{description}\n\n{'#shorts #ocean #deepsea' if last_light else '#shorts #space #cosmos'}\n\n"
        f"TAGS:\n{', '.join(short_tags)}\n",
        encoding="utf-8",
    )
    print(f"Finished Short #{part} ({offset:.1f}s, 1080x1920) -> {final_short}")
    return final_short


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a 9:16 YouTube Short from an episode JSON.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode JSON.")
    parser.add_argument("--out", default=PROJECT_ROOT / "output", type=Path, help="Output folder.")
    parser.add_argument("--max-sec", type=float, default=55.0, help="Maximum Short duration in seconds.")
    parser.add_argument("--part", type=int, default=1, help="Short part index (1 = opening, 2 = midpoint).")
    args = parser.parse_args()
    build_short(args.episode, args.out, args.max_sec, part=args.part)


if __name__ == "__main__":
    main()
