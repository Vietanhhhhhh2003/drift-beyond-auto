"""Automated Space / Deep Sea YouTube Documentary Video Builder with motion, particles & subtitles."""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import threading
from pathlib import Path

import edge_tts
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from ambient_gen import generate_space_ambient
from mascot_gen import detect_mascot_theme, ensure_space_mascot
from nasa_fetcher import fetch_nasa_media, load_used_nasa_ids

WIDTH = 1920
HEIGHT = 1080
FPS = 30
SCENE_PAUSE_SEC = 0.7
CHAPTER_PAUSE_SEC = 1.5
XFADE_SEC = 0.55
XFADE_SEC = 0.5
SAMPLE_GAP_SEC = 0.25


_ENCODER_CACHE: dict[str, list[str]] = {}
_ENCODER_LOCK = threading.Lock()


def _get_fast_vcodec_args(ffmpeg_exe: str) -> list[str]:
    """Use Intel QSV hardware encoding when available (e.g. Iris Xe), else libx264 ultrafast."""
    with _ENCODER_LOCK:
        if ffmpeg_exe in _ENCODER_CACHE:
            return list(_ENCODER_CACHE[ffmpeg_exe])
        proc = subprocess.run(
            [ffmpeg_exe, "-y", "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1", "-c:v", "h264_qsv", "-f", "null", "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0:
            args = ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "20", "-pix_fmt", "yuv420p"]
        else:
            args = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p"]
        _ENCODER_CACHE[ffmpeg_exe] = args
        return list(args)


def run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr[-1200:]}")
    return proc


def get_media_duration(ffmpeg_exe: str, media_path: Path) -> float:
    """Parse duration in seconds from ffmpeg -i stderr output."""
    proc = subprocess.run(
        [ffmpeg_exe, "-i", str(media_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not match:
        raise RuntimeError(f"Could not determine duration for {media_path}")
    h, m, s = int(match.group(1)), int(match.group(2)), float(match.group(3))
    return h * 3600 + m * 60 + s


async def synthesize_tts(text: str, voice: str, rate: str, mp3_out: Path, srt_out: Path) -> None:
    """Generate English narration MP3 + SRT using free Edge-TTS with retries."""
    last_exc: Exception | None = None
    for attempt in range(1, 5):
        try:
            communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
            submaker = edge_tts.SubMaker()
            with mp3_out.open("wb") as audio_file:
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        audio_file.write(chunk["data"])
                    elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                        submaker.feed(chunk)
            srt_out.write_text(submaker.get_srt(), encoding="utf-8")
            await asyncio.sleep(0.35)
            return
        except Exception as exc:
            last_exc = exc
            wait_sec = 2 * attempt
            print(f"TTS retry {attempt}/4 after error ({exc}); waiting {wait_sec}s...")
            await asyncio.sleep(wait_sec)
    raise RuntimeError(f"Edge-TTS failed after 4 attempts: {last_exc}")


def _parse_srt_time(ts: str) -> float:
    hms, ms = ts.strip().split(",")
    h, m, s = (int(x) for x in hms.split(":"))
    return h * 3600 + m * 60 + s + int(ms) / 1000.0


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def shift_srt_entries(
    srt_text: str,
    offset_sec: float,
    start_index: int,
    max_chars_line: int = 36,
    prev_end: float = 0.0,
) -> tuple[list[str], int, float]:
    """Shift timestamps in an SRT block, splitting long captions into max 2-line non-overlapping chunks."""
    blocks = [b.strip() for b in re.split(r"\r?\n\r?\n", srt_text.strip()) if b.strip()]
    out_blocks: list[str] = []
    idx = start_index
    max_chunk_chars = max_chars_line * 2
    last_end = prev_end

    for block in blocks:
        lines = block.splitlines()
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        start_str, end_str = lines[1].split("-->")
        t_start = _parse_srt_time(start_str) + offset_sec
        t_end = _parse_srt_time(end_str) + offset_sec
        full_text = " ".join(ln.strip() for ln in lines[2:] if ln.strip())
        if not full_text:
            continue

        words = full_text.split()
        chunks: list[str] = []
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip()
            if len(cand) <= max_chunk_chars:
                cur = cand
            else:
                if cur:
                    chunks.append(cur)
                cur = w
        if cur:
            chunks.append(cur)

        total_dur = max(0.4, t_end - t_start)
        total_len = max(1, sum(len(c) for c in chunks))
        cur_t = max(t_start, last_end + 0.02 if last_end > 0 else t_start)

        for c_i, chunk in enumerate(chunks):
            c_dur = total_dur * (len(chunk) / total_len) if c_i < len(chunks) - 1 else max(0.3, (t_start + total_dur) - cur_t)
            c_end = cur_t + max(0.3, c_dur)

            if len(chunk) <= max_chars_line:
                wrapped = chunk
            else:
                mid = len(chunk) // 2
                split_pos = chunk.rfind(" ", 0, max_chars_line + 1)
                if split_pos <= 0:
                    split_pos = chunk.find(" ", mid)
                if split_pos > 0:
                    wrapped = chunk[:split_pos].strip() + "\n" + chunk[split_pos + 1 :].strip()
                else:
                    wrapped = chunk

            out_blocks.append(f"{idx}\n{_format_srt_time(cur_t)} --> {_format_srt_time(c_end)}\n{wrapped}")
            idx += 1
            cur_t = c_end + 0.02
            last_end = c_end

    return out_blocks, idx, last_end


def create_chapter_overlay(chapter_title: str, out_png: Path) -> Path:
    """Create a transparent 1920x1080 PNG with clean chapter badge."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font = None
    for font_candidate in (
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(font_candidate).is_file():
            font = ImageFont.truetype(font_candidate, 34)
            break
    if font is None:
        font = ImageFont.load_default()

    text = chapter_title.upper()
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 24, 14
    x0, y0 = 72, 68

    draw.rounded_rectangle(
        [x0, y0, x0 + tw + pad_x * 2 + 10, y0 + th + pad_y * 2],
        radius=10,
        fill=(10, 14, 26, 195),
        outline=(110, 175, 255, 130),
        width=2,
    )
    # Glowing left accent bar
    draw.rounded_rectangle(
        [x0 + 6, y0 + 8, x0 + 12, y0 + th + pad_y * 2 - 8],
        radius=3,
        fill=(100, 210, 255, 240),
    )
    draw.text((x0 + pad_x + 8, y0 + pad_y - 2), text, font=font, fill=(238, 244, 255, 250))
    img.save(out_png, "PNG")
    return out_png


_CALLOUT_RE = re.compile(
    r"\b((?:minus\s+)?\d[\d,]*(?:\.\d+)?(?:\s+(?:hundred|thousand|million|billion|trillion))?\s+"
    r"(?:meters?|kilometers?|km|miles?|feet|light-years?|years?|days?|hours?|minutes?|seconds?|"
    r"degrees?(?:\s+(?:Fahrenheit|Celsius))?|Kelvin|percent|times|octaves|tons?|atmospheres?|bars?))\b",
    re.IGNORECASE,
)


def extract_data_callout(narration: str) -> str | None:
    """Extract a concise scientific stat/number phrase for a mid-scene documentary callout."""
    m = _CALLOUT_RE.search(narration)
    if not m:
        return None
    stat = " ".join(m.group(1).split())
    return stat.upper() if len(stat) <= 34 else None


def create_callout_overlay(callout_text: str, out_png: Path) -> Path:
    """Create a sleek lower-left translucent scientific data callout badge."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_lbl = ImageFont.load_default()
    font_val = ImageFont.load_default()
    for font_candidate in (
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(font_candidate).is_file():
            font_lbl = ImageFont.truetype(font_candidate, 18)
            font_val = ImageFont.truetype(font_candidate, 30)
            break

    lbl = "KEY METRIC"
    bb1 = draw.textbbox((0, 0), lbl, font=font_lbl)
    bb2 = draw.textbbox((0, 0), callout_text, font=font_val)
    bw = max(bb1[2] - bb1[0], bb2[2] - bb2[0])
    bh = (bb1[3] - bb1[1]) + (bb2[3] - bb2[1]) + 8

    x0, y0 = 72, HEIGHT - 220
    pad_x, pad_y = 20, 12
    draw.rounded_rectangle(
        [x0, y0, x0 + bw + pad_x * 2 + 10, y0 + bh + pad_y * 2],
        radius=10,
        fill=(10, 18, 34, 195),
        outline=(255, 205, 80, 165),
        width=2,
    )
    draw.rounded_rectangle(
        [x0 + 6, y0 + 8, x0 + 11, y0 + bh + pad_y * 2 - 8],
        radius=3,
        fill=(255, 205, 80, 240),
    )
    draw.text((x0 + pad_x + 6, y0 + pad_y - 2), lbl, font=font_lbl, fill=(160, 210, 255, 230))
    draw.text((x0 + pad_x + 6, y0 + pad_y + (bb1[3] - bb1[1]) + 4), callout_text, font=font_val, fill=(255, 225, 130, 255))
    img.save(out_png, "PNG")
    return out_png


def create_watermark_overlay(channel_name: str, out_png: Path) -> Path:
    """Create a subtle top-right transparent channel watermark PNG."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font = None
    for font_candidate in (
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(font_candidate).is_file():
            font = ImageFont.truetype(font_candidate, 26)
            break
    if font is None:
        font = ImageFont.load_default()

    text = channel_name.upper()
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    x = WIDTH - tw - 48
    y = 38
    draw.text((x + 1, y + 1), text, font=font, fill=(0, 0, 0, 110))
    draw.text((x, y), text, font=font, fill=(235, 242, 255, 130))
    img.save(out_png, "PNG")
    return out_png


def create_outro_cta_overlay(channel_name: str, out_png: Path) -> Path:
    """Create a 1920x1080 transparent Like & Subscribe end-card overlay for the Outro scene."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_title = ImageFont.load_default()
    font_sub = ImageFont.load_default()
    font_btn = ImageFont.load_default()
    for candidate in (
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(candidate).is_file():
            font_title = ImageFont.truetype(candidate, 42)
            font_btn = ImageFont.truetype(candidate, 30)
            break
    for candidate in (
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(candidate).is_file():
            font_sub = ImageFont.truetype(candidate, 24)
            break

    card_w, card_h = 980, 180
    x0 = (WIDTH - card_w) // 2
    y0 = HEIGHT - 270
    draw.rounded_rectangle(
        [x0, y0, x0 + card_w, y0 + card_h],
        radius=20,
        fill=(10, 15, 32, 215),
        outline=(100, 195, 255, 170),
        width=3,
    )

    # Left channel title & prompt
    draw.text((x0 + 42, y0 + 34), f"{channel_name.upper()}", font=font_title, fill=(242, 247, 255, 255))
    draw.text(
        (x0 + 42, y0 + 96),
        "Enjoyed the journey? Leave a Like & Subscribe for daily documentaries",
        font=font_sub,
        fill=(185, 215, 255, 240),
    )

    # Like pill
    like_x, like_y, like_w, like_h = x0 + card_w - 415, y0 + 54, 155, 68
    draw.rounded_rectangle(
        [like_x, like_y, like_x + like_w, like_y + like_h],
        radius=34,
        fill=(32, 72, 145, 245),
        outline=(120, 205, 255, 230),
        width=2,
    )
    like_txt = "LIKE"
    lbb = draw.textbbox((0, 0), like_txt, font=font_btn)
    draw.text(
        (like_x + (like_w - (lbb[2] - lbb[0])) // 2, like_y + 15),
        like_txt,
        font=font_btn,
        fill=(245, 250, 255, 255),
    )

    # Subscribe pill
    sub_x, sub_y, sub_w, sub_h = x0 + card_w - 240, y0 + 54, 205, 68
    draw.rounded_rectangle(
        [sub_x, sub_y, sub_x + sub_w, sub_y + sub_h],
        radius=34,
        fill=(220, 38, 38, 250),
        outline=(255, 160, 160, 210),
        width=2,
    )
    sub_txt = "SUBSCRIBE"
    sbb = draw.textbbox((0, 0), sub_txt, font=font_btn)
    draw.text(
        (sub_x + (sub_w - (sbb[2] - sbb[0])) // 2, sub_y + 15),
        sub_txt,
        font=font_btn,
        fill=(255, 255, 255, 255),
    )

    img.save(out_png, "PNG")
    return out_png


def ensure_stardust_overlay(ffmpeg_exe: str, cache_dir: Path) -> Path:
    """Create a cached 10-second looping drifting star-dust MP4 overlay."""
    out_mp4 = cache_dir / "stardust_overlay_10s.mp4"
    if out_mp4.is_file() and out_mp4.stat().st_size > 20_000:
        return out_mp4

    cache_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(2026)
    particles = [
        (
            rng.uniform(0, WIDTH),
            rng.uniform(0, HEIGHT),
            rng.uniform(12.0, 38.0),  # horizontal drift px/sec
            rng.uniform(-8.0, -2.0),  # slight upward drift px/sec
            rng.choice([1, 1, 2, 2, 3]),
            rng.randint(80, 200),
        )
        for _ in range(90)
    ]

    frames_dir = cache_dir / "_stardust_frames"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)

    duration_sec = 8
    total_frames = duration_sec * FPS
    for f_idx in range(total_frames):
        t = f_idx / FPS
        frame = Image.new("RGB", (WIDTH // 2, HEIGHT // 2), (0, 0, 0))
        draw = ImageDraw.Draw(frame)
        for x0, y0, vx, vy, r, alpha in particles:
            x = ((x0 + vx * t) % WIDTH) / 2.0
            y = ((y0 + vy * t) % HEIGHT) / 2.0
            draw.ellipse((x - r, y - r, x + r, y + r), fill=(alpha, alpha, min(255, alpha + 25)))
        frame.save(frames_dir / f"f_{f_idx:04d}.png", "PNG")

    run_cmd([
        ffmpeg_exe, "-y",
        "-framerate", str(FPS),
        "-i", str(frames_dir / "f_%04d.png"),
        "-vf", f"scale={WIDTH}:{HEIGHT}:flags=bilinear",
        "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ])
    shutil.rmtree(frames_dir, ignore_errors=True)
    return out_mp4


def _camera_expr(motion_idx: int, frames: int) -> str:
    """Return varied smooth Ken Burns zoompan filter expressions across 6 directions."""
    mode = motion_idx % 6
    if mode == 0:  # Slow zoom in
        return f"zoompan=z='min(zoom+0.0007,1.22)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"
    if mode == 1:  # Slow zoom out
        return f"zoompan=z='max(1.22-on*0.0007,1.02)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"
    if mode == 2:  # Pan left to right
        return f"zoompan=z='1.15':x='(iw-iw/zoom)*on/{frames}':y='ih/2-(ih/zoom/2)':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"
    if mode == 3:  # Pan right to left
        return f"zoompan=z='1.15':x='(iw-iw/zoom)*(1-on/{frames})':y='ih/2-(ih/zoom/2)':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"
    if mode == 4:  # Diagonal drift top-left to bottom-right
        return f"zoompan=z='1.16':x='(iw-iw/zoom)*on/{frames}':y='(ih-ih/zoom)*on/{frames}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"
    # Slow upward drift
    return f"zoompan=z='1.14':x='iw/2-(iw/zoom/2)':y='(ih-ih/zoom)*(1-on/{frames})':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"


def _theme_grade_filter(theme: str) -> str:
    """Subtle documentary color grading per niche ('ocean' vs 'space')."""
    if theme == "ocean":
        return "eq=contrast=1.06:saturation=1.10,colorbalance=bs=0.05:gs=0.02:rs=-0.03"
    return "eq=contrast=1.07:saturation=1.08,colorbalance=bs=0.03:rs=0.01"


def render_scene_clip(
    ffmpeg_exe: str,
    media_path: Path,
    media_type: str,
    audio_path: Path,
    stardust_mp4: Path,
    mascot_mov: Path | None,
    watermark_png: Path | None,
    cta_png: Path | None,
    callout_png: Path | None,
    duration: float,
    motion_idx: int,
    overlay_png: Path | None,
    out_mp4: Path,
    theme: str = "space",
    mascot_mode: str = "intro",
    pause_sec: float = SCENE_PAUSE_SEC,
    is_first: bool = False,
    is_last: bool = False,
) -> None:
    """Render a 1920x1080 scene MP4 with varied camera motion, grading, timed mascot, callout & audio."""
    frames = max(1, int(round(duration * FPS)))
    fade_out_start = max(0.0, duration - 0.6)
    grade = _theme_grade_filter(theme)
    edge_fades = []
    if is_first:
        edge_fades.append("fade=t=in:st=0:d=0.6")
    if is_last:
        edge_fades.append(f"fade=t=out:st={fade_out_start:.2f}:d=0.6")
    edge_suffix = ("," + ",".join(edge_fades)) if edge_fades else ""

    if media_type == "video":
        video_chain = (
            f"[0:v]setpts=PTS-STARTPTS,scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},fps={FPS},"
            f"{grade}{edge_suffix}[vbg]"
        )
        input_args = ["-stream_loop", "-1", "-i", str(media_path)]
    else:
        zp = _camera_expr(motion_idx, frames)
        video_chain = (
            f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},"
            f"{zp},"
            f"{grade}{edge_suffix}[vbg]"
        )
        input_args = ["-loop", "1", "-i", str(media_path)]

    cmd = [ffmpeg_exe, "-y", *input_args, "-i", str(audio_path), "-stream_loop", "-1", "-i", str(stardust_mp4)]

    # Add only luma (c0) from stardust so U/V chroma stays 100% natural
    chains = [video_chain, "[vbg][2:v]blend=c0_mode=addition:c0_opacity=0.28:c1_expr='A':c2_expr='A'[vstar]"]
    current_v = "[vstar]"
    next_idx = 3

    # Show mascot + live waveform only on chapter openings (first ~10s) or Outro, not constantly 100%
    show_mascot_here = mascot_mov is not None and mascot_mode in ("intro", "always")
    if show_mascot_here:
        wave_chain = f"[1:a]showwaves=s=210x38:mode=cline:colors=0x78D2FF@0.80:rate={FPS}"
        if mascot_mode == "intro" and duration > 11.0:
            wave_chain += ",fade=t=in:st=0.2:d=0.4:alpha=1,fade=t=out:st=9.6:d=0.8:alpha=1"
            wave_enable = ":enable='between(t,0.1,10.5)'"
        else:
            wave_enable = ""
        chains.append(f"{wave_chain}[wave]")
        chains.append(f"{current_v}[wave]overlay=W-w-60:H-h-14:shortest=1{wave_enable}[vwave]")
        current_v = "[vwave]"

        cmd.extend(["-stream_loop", "-1", "-i", str(mascot_mov)])
        if mascot_mode == "intro" and duration > 11.0:
            chains.append(f"[{next_idx}:v]fade=t=in:st=0.2:d=0.5:alpha=1,fade=t=out:st=9.6:d=0.8:alpha=1[mas]")
            mas_src = "[mas]"
            mas_enable = ":enable='between(t,0.1,10.5)'"
        else:
            mas_src = f"[{next_idx}:v]"
            mas_enable = ""
        chains.append(
            f"{current_v}{mas_src}overlay=x='W-w-16+8*sin(t*0.7)':y='H-h-34+6*cos(t*0.9)':shortest=1{mas_enable}[vmas]"
        )
        current_v = "[vmas]"
        next_idx += 1

    if watermark_png is not None:
        cmd.extend(["-loop", "1", "-i", str(watermark_png)])
        chains.append(f"{current_v}[{next_idx}:v]overlay=0:0:shortest=1[vwm]")
        current_v = "[vwm]"
        next_idx += 1

    if callout_png is not None and duration > 7.2:
        cmd.extend(["-loop", "1", "-i", str(callout_png)])
        chains.append(f"[{next_idx}:v]fade=t=in:st=2.2:d=0.4:alpha=1,fade=t=out:st=6.4:d=0.5:alpha=1[cal]")
        chains.append(f"{current_v}[cal]overlay=0:0:enable='between(t,2.1,7.0)'[vcal]")
        current_v = "[vcal]"
        next_idx += 1

    if cta_png is not None:
        cmd.extend(["-loop", "1", "-i", str(cta_png)])
        chains.append(f"[{next_idx}:v]fade=t=in:st=0.5:d=0.6:alpha=1[cta]")
        chains.append(f"{current_v}[cta]overlay=0:0:shortest=1[vcta]")
        current_v = "[vcta]"
        next_idx += 1

    if overlay_png is not None:
        cmd.extend(["-loop", "1", "-i", str(overlay_png)])
        chains.append(f"[{next_idx}:v]fade=t=in:st=0.2:d=0.4:alpha=1,fade=t=out:st=3.4:d=0.5:alpha=1[ov]")
        chains.append(f"{current_v}[ov]overlay=0:0:enable='between(t,0.1,4.0)'[vout]")
        current_v = "[vout]"

    chains.append(f"[1:a]apad=pad_dur={pause_sec}[aout]")
    filter_complex = ";".join(chains)

    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", current_v,
        "-map", "[aout]",
        "-t", f"{duration:.3f}",
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "192k",
        "-ar", "44100",
        "-ac", "2",
        str(out_mp4),
    ])
    run_cmd(cmd)


def merge_clips_with_xfade(
    ffmpeg_exe: str,
    clips: list[Path],
    durations: list[float],
    work_dir: Path,
    out_mp4: Path,
    fade_sec: float = XFADE_SEC,
) -> None:
    """Merge scene clips with smooth cross-dissolves in memory-safe batches."""
    if len(clips) == 1:
        shutil.copyfile(clips[0], out_mp4)
        return

    def _merge_batch(batch_clips: list[Path], batch_durs: list[float], dest: Path) -> float:
        if len(batch_clips) == 1:
            shutil.copyfile(batch_clips[0], dest)
            return batch_durs[0]
        cmd = [ffmpeg_exe, "-y"]
        for c in batch_clips:
            cmd.extend(["-i", str(c)])
        v_chains: list[str] = []
        a_chains: list[str] = []
        cur_v = "[0:v]"
        cur_a = "[0:a]"
        running_dur = batch_durs[0]
        for i in range(1, len(batch_clips)):
            offset = max(0.05, running_dur - fade_sec)
            out_v = f"[vx{i}]" if i < len(batch_clips) - 1 else "[vout]"
            out_a = f"[ax{i}]" if i < len(batch_clips) - 1 else "[aout]"
            v_chains.append(f"{cur_v}[{i}:v]xfade=transition=fade:duration={fade_sec:.2f}:offset={offset:.3f}{out_v}")
            a_chains.append(f"{cur_a}[{i}:a]acrossfade=d={fade_sec:.2f}:c1=tri:c2=tri{out_a}")
            cur_v = out_v
            cur_a = out_a
            running_dur = offset + batch_durs[i]
        run_cmd([
            *cmd,
            "-filter_complex", ";".join(v_chains + a_chains),
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            str(dest),
        ])
        return running_dur

    chunk_size = 8
    if len(clips) <= chunk_size:
        _merge_batch(clips, durations, out_mp4)
        return

    chunk_paths: list[Path] = []
    chunk_durs: list[float] = []
    for c_idx in range(0, len(clips), chunk_size):
        sub_clips = clips[c_idx : c_idx + chunk_size]
        sub_durs = durations[c_idx : c_idx + chunk_size]
        c_path = work_dir / f"chunk_{c_idx // chunk_size:02d}.mp4"
        c_dur = _merge_batch(sub_clips, sub_durs, c_path)
        chunk_paths.append(c_path)
        chunk_durs.append(c_dur)
    _merge_batch(chunk_paths, chunk_durs, out_mp4)


def append_audio_sample(
    ffmpeg_exe: str, narration_path: Path, sample_path: Path, output_path: Path, sample_duration: float
) -> None:
    fade_duration = min(0.2, sample_duration / 2)
    gap_ms = round(SAMPLE_GAP_SEC * 1000)
    stereo = "aformat=sample_rates=44100:channel_layouts=stereo"
    run_cmd([
        ffmpeg_exe, "-y", "-i", str(narration_path), "-i", str(sample_path),
        "-filter_complex",
        f"[0:a]{stereo}[speech];"
        f"[1:a]loudnorm=I=-25:TP=-4:LRA=7,{stereo},"
        f"afade=t=in:d={fade_duration:.3f},"
        f"afade=t=out:st={sample_duration - fade_duration:.3f}:d={fade_duration:.3f},"
        f"adelay={gap_ms}:all=1[sample];[speech][sample]concat=n=2:v=0:a=1[out]",
        "-map", "[out]", "-c:a", "pcm_s16le", str(output_path),
    ])


def format_yt_timestamp(seconds: float) -> str:
    total = int(seconds)
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def build_episode(episode_path: Path, out_dir: Path, resume: bool = False) -> Path:
    data = json.loads(episode_path.read_text(encoding="utf-8-sig"))
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", episode_path.stem).strip("_")
    title = data["title"]
    voice = data.get("voice", "en-US-AndrewNeural")
    rate = data.get("rate", "-8%")
    ambient_vol = float(data.get("ambient_volume", 0.14))
    burn_subtitles = bool(data.get("burn_subtitles", True))
    use_mascot = bool(data.get("mascot", True))
    channel_name = str(data.get("channel_name", "Drift Beyond")).strip()
    scenes = list(data["scenes"])
    if data.get("include_outro", True):
        outro_text = data.get(
            "outro_text",
            f"Thank you for drifting beyond with us tonight. If you enjoyed this quiet journey, "
            f"leave a like and subscribe to {channel_name or 'Drift Beyond'} for more calm space and deep-sea documentaries. "
            f"Rest well, and we will see you beyond the next horizon.",
        )
        scenes.append({
            "chapter": f"Outro — {channel_name or 'Drift Beyond'}",
            "query": data.get("outro_query", "milky way night sky stars"),
            "media_type": "video",
            "narration": outro_text,
            "is_outro": True,
        })

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    work_dir = out_dir.parent / "work" / slug
    cache_dir = out_dir.parent / "assets_cache"
    if work_dir.exists() and not resume:
        shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    stardust_mp4 = ensure_stardust_overlay(ffmpeg_exe, cache_dir)
    mascot_theme = detect_mascot_theme(data)
    mascot_mov = ensure_space_mascot(ffmpeg_exe, cache_dir, theme=mascot_theme) if use_mascot else None
    watermark_png = create_watermark_overlay(channel_name, work_dir / "watermark.png") if channel_name else None
    used_nasa_ids = load_used_nasa_ids(cache_dir / "used_nasa_ids.json")

    scene_clips: list[Path] = []
    scene_durations: list[float] = []
    all_srt_blocks: list[str] = []
    srt_idx = 1
    srt_last_end = 0.0
    current_offset = 0.0
    chapters_meta: list[str] = []
    sample_credits: list[str] = []
    scene_tasks: list[dict] = []
    last_chapter = None
    for idx, scene in enumerate(scenes, start=1):
        mp3_path = work_dir / f"scene_{idx:02d}.mp3"
        srt_path = work_dir / f"scene_{idx:02d}.srt"
        clip_path = work_dir / f"scene_{idx:02d}.mp4"
        audio_sample = scene.get("audio_sample")
        sample_path = None
        sample_duration = 0.0
        if audio_sample:
            sample_path = Path(__file__).resolve().parent / audio_sample["file"]
            sample_hash = hashlib.sha256(sample_path.read_bytes())
            sample_hash.update(json.dumps([scene["narration"], voice, rate]).encode("utf-8"))
            sample_duration = get_media_duration(ffmpeg_exe, sample_path)
            clip_path = work_dir / f"scene_{idx:02d}_sample_{sample_hash.hexdigest()[:12]}.mp4"
            sample_credits.append(f'{audio_sample["label"]}: {audio_sample["source"]}')

        chapter = scene.get("chapter")
        overlay_png = None
        is_chapter_start = bool(chapter and chapter != last_chapter)
        if is_chapter_start:
            overlay_png = create_chapter_overlay(chapter, work_dir / f"overlay_{idx:02d}.png")
            last_chapter = chapter

        pause_sec = CHAPTER_PAUSE_SEC if (is_chapter_start and idx > 1) else SCENE_PAUSE_SEC
        scene_tasks.append({
            "idx": idx,
            "scene": scene,
            "mp3_path": mp3_path,
            "srt_path": srt_path,
            "clip_path": clip_path,
            "audio_sample": audio_sample,
            "sample_path": sample_path,
            "sample_duration": sample_duration,
            "chapter": chapter,
            "overlay_png": overlay_png,
            "is_chapter_start": is_chapter_start,
            "pause_sec": pause_sec,
        })

    media_lock = threading.Lock()
    print_lock = threading.Lock()
    workers = max(2, min(4, os.cpu_count() or 2))

    def _process_scene(task: dict) -> tuple[Path, float]:
        idx = task["idx"]
        scene = task["scene"]
        mp3_path = task["mp3_path"]
        srt_path = task["srt_path"]
        clip_path = task["clip_path"]
        audio_sample = task["audio_sample"]
        sample_path = task["sample_path"]
        sample_duration = task["sample_duration"]
        chapter = task["chapter"]
        overlay_png = task["overlay_png"]
        is_chapter_start = task["is_chapter_start"]
        pause_sec = task["pause_sec"]

        if resume and clip_path.is_file() and clip_path.stat().st_size > 10_000 and srt_path.is_file() and mp3_path.is_file():
            scene_dur = get_media_duration(ffmpeg_exe, clip_path)
            with print_lock:
                print(f"[{idx}/{len(scenes)}] Reusing {clip_path.name} ({scene_dur:.1f}s)")
            return clip_path, scene_dur

        asyncio.run(synthesize_tts(scene["narration"], voice, rate, mp3_path, srt_path))
        speech_dur = get_media_duration(ffmpeg_exe, mp3_path)
        audio_path = mp3_path
        if audio_sample:
            audio_path = clip_path.with_suffix(".wav")
            append_audio_sample(ffmpeg_exe, mp3_path, sample_path, audio_path, sample_duration)
            speech_dur = get_media_duration(ffmpeg_exe, audio_path)
        scene_dur = speech_dur + pause_sec

        with media_lock:
            media_path, resolved_type = fetch_nasa_media(
                scene["query"],
                scene.get("media_type", "video"),
                cache_dir,
                used_ids=used_nasa_ids,
                record_usage=not bool(scene.get("is_outro")),
            )
        with print_lock:
            print(f"[{idx}/{len(scenes)}] {chapter or scene['query']} ({resolved_type}: {media_path.name})")

        cta_png = (
            create_outro_cta_overlay(channel_name or "Drift Beyond", work_dir / f"cta_{idx:02d}.png")
            if scene.get("is_outro")
            else None
        )
        callout_txt = None if scene.get("is_outro") else extract_data_callout(scene["narration"])
        callout_png = (
            create_callout_overlay(callout_txt, work_dir / f"callout_{idx:02d}.png")
            if callout_txt
            else None
        )
        mascot_mode = "always" if (idx == 1 or scene.get("is_outro")) else ("intro" if is_chapter_start else "none")

        render_scene_clip(
            ffmpeg_exe=ffmpeg_exe,
            media_path=media_path,
            media_type=resolved_type,
            audio_path=audio_path,
            stardust_mp4=stardust_mp4,
            mascot_mov=mascot_mov,
            watermark_png=watermark_png,
            cta_png=cta_png,
            callout_png=callout_png,
            duration=scene_dur,
            motion_idx=idx - 1,
            overlay_png=overlay_png,
            out_mp4=clip_path,
            theme=mascot_theme,
            mascot_mode=mascot_mode,
            pause_sec=pause_sec,
            is_first=(idx == 1),
            is_last=(idx == len(scenes)),
        )
        if audio_sample:
            scene_dur = get_media_duration(ffmpeg_exe, clip_path)
        return clip_path, scene_dur

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rendered = list(pool.map(_process_scene, scene_tasks))

    for task, (clip_path, scene_dur) in zip(scene_tasks, rendered):
        idx = task["idx"]
        srt_path = task["srt_path"]
        mp3_path = task["mp3_path"]
        audio_sample = task["audio_sample"]
        sample_duration = task["sample_duration"]
        if task["is_chapter_start"] and task["chapter"]:
            chapters_meta.append(f"{format_yt_timestamp(current_offset)} {task['chapter']}")

        scene_clips.append(clip_path)
        scene_durations.append(scene_dur)

        scene_srt = srt_path.read_text(encoding="utf-8")
        if audio_sample:
            sample_start = get_media_duration(ffmpeg_exe, mp3_path) + SAMPLE_GAP_SEC
            sample_end = sample_start + sample_duration
            scene_srt = (
                f"{scene_srt.rstrip()}\n\n0\n"
                f"{_format_srt_time(sample_start)} --> {_format_srt_time(sample_end)}\n"
                f'[{audio_sample["label"]}]\n'
            )
        blocks, srt_idx, srt_last_end = shift_srt_entries(scene_srt, current_offset, srt_idx, prev_end=srt_last_end)
        all_srt_blocks.extend(blocks)
        current_offset += scene_dur - (XFADE_SEC if idx < len(scenes) else 0.0)

    merged_mp4 = work_dir / "merged.mp4"
    merge_clips_with_xfade(ffmpeg_exe, scene_clips, scene_durations, work_dir, merged_mp4, fade_sec=XFADE_SEC)

    final_srt = out_dir / f"{slug}.srt"
    final_srt.write_text("\n\n".join(all_srt_blocks) + "\n", encoding="utf-8")

    ambient_wav = generate_space_ambient(work_dir / "ambient.wav", current_offset + 1.0)
    final_mp4 = out_dir / f"{slug}.mp4"

    audio_filter = f"[1:a]volume={ambient_vol:.2f}[amb];[0:a][amb]amix=inputs=2:duration=first:dropout_transition=2[aout]"
    if burn_subtitles:
        # Escape Windows path for FFmpeg subtitles filter
        srt_escaped = final_srt.resolve().as_posix().replace(":", "\\:")
        sub_style = "FontName=Segoe UI,FontSize=13,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BackColour=&H80000000,BorderStyle=1,Outline=1.5,Shadow=1,MarginL=24,MarginR=24,MarginV=24,Alignment=2,WrapStyle=2"
        run_cmd([
            ffmpeg_exe, "-y",
            "-i", str(merged_mp4),
            "-i", str(ambient_wav),
            "-filter_complex", f"[0:v]subtitles='{srt_escaped}':force_style='{sub_style}'[vsub];{audio_filter}",
            "-map", "[vsub]",
            "-map", "[aout]",
            "-c:v", "libx264", "-preset", "superfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            str(final_mp4),
        ])
    else:
        run_cmd([
            ffmpeg_exe, "-y",
            "-i", str(merged_mp4),
            "-i", str(ambient_wav),
            "-filter_complex", audio_filter,
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            str(final_mp4),
        ])

    base_desc = data.get("description", "").strip()
    hashtags = (
        "#DeepSea #OceanDocumentary #SleepDocumentary #DriftBeyond"
        if mascot_theme == "ocean"
        else "#SpaceDocumentary #Astronomy #SleepDocumentary #DriftBeyond"
    )
    learner_note = (
        "🎧 Put on headphones, dim your screen, or turn on CC (Captions) to relax, sleep, or practice English listening.\n"
        f"{hashtags}"
    )
    combined_desc = f"{base_desc}\n\n{learner_note}".strip()
    if sample_credits:
        combined_desc += "\n\nAudio excerpts\n" + "\n".join(dict.fromkeys(sample_credits))

    meta_txt = out_dir / f"{slug}_youtube_meta.txt"
    meta_txt.write_text(
        f"TITLE:\n{title}\n\n"
        f"DESCRIPTION:\n{combined_desc}\n\n"
        f"CHAPTERS:\n" + "\n".join(chapters_meta) + "\n\n"
        f"TAGS:\n{', '.join(data.get('tags', []))}\n",
        encoding="utf-8",
    )
    print(f"Finished! Video ({current_offset:.1f}s) -> {final_mp4}")
    return final_mp4


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a Space/Deep Sea documentary video automatically.")
    parser.add_argument("--episode", required=True, type=Path, help="Path to episode JSON script.")
    parser.add_argument("--out", default=Path("D:/yt-space-auto/output"), type=Path, help="Output folder.")
    parser.add_argument("--resume", action="store_true", help="Reuse already-rendered scene clips in work dir.")
    args = parser.parse_args()
    build_episode(args.episode, args.out, resume=args.resume)


if __name__ == "__main__":
    main()
