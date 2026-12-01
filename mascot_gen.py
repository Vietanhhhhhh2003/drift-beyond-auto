"""Generate a looping transparent Space Explorer Mascot overlay (.mov RGBA)."""

from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw


def ensure_space_mascot(ffmpeg_exe: str, cache_dir: Path, size: int = 260) -> Path:
    """
    Create a cached 4-second looping RGBA .mov of an animated mini-astronaut / stick-explorer mascot
    with floating motion, blinking eyes, glowing visor voice bars, and gentle arm wave.
    """
    out_mov = cache_dir / "space_mascot_4s.mov"
    if out_mov.is_file() and out_mov.stat().st_size > 20_000:
        return out_mov

    cache_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = cache_dir / "_mascot_frames"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)

    fps = 30
    duration_sec = 4
    total_frames = fps * duration_sec
    cx = size // 2

    for idx in range(total_frames):
        t = idx / fps
        phase = 2.0 * math.pi * (idx / total_frames)
        bob_y = math.sin(phase * 2.0) * 8.0
        wave_angle = math.sin(phase * 3.0) * 14.0
        blink = (idx % 90) in (84, 85, 86)

        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Soft cosmic glow behind mascot
        glow_r = 76 + int(4 * math.sin(phase * 2.0))
        draw.ellipse(
            (cx - glow_r, 125 + bob_y - glow_r, cx + glow_r, 125 + bob_y + glow_r),
            fill=(70, 140, 255, 28),
        )

        # Jetpack
        draw.rounded_rectangle(
            (cx - 40, 128 + bob_y, cx + 40, 188 + bob_y),
            radius=12,
            fill=(65, 82, 115, 240),
            outline=(140, 185, 255, 200),
            width=2,
        )

        # Stick-astronaut legs
        leg_swing = math.sin(phase * 2.0) * 5.0
        draw.line((cx - 14, 192 + bob_y, cx - 18, 228 + bob_y + leg_swing), fill=(230, 238, 255, 255), width=7)
        draw.line((cx + 14, 192 + bob_y, cx + 18, 228 + bob_y - leg_swing), fill=(230, 238, 255, 255), width=7)
        # Boots
        draw.rounded_rectangle((cx - 28, 222 + bob_y + leg_swing, cx - 10, 234 + bob_y + leg_swing), radius=4, fill=(95, 165, 255, 255))
        draw.rounded_rectangle((cx + 10, 222 + bob_y - leg_swing, cx + 28, 234 + bob_y - leg_swing), radius=4, fill=(95, 165, 255, 255))

        # Torso suit
        draw.rounded_rectangle(
            (cx - 28, 124 + bob_y, cx + 28, 196 + bob_y),
            radius=16,
            fill=(235, 242, 255, 255),
            outline=(110, 165, 255, 255),
            width=3,
        )
        # Chest badge
        draw.ellipse((cx - 10, 146 + bob_y, cx + 10, 166 + bob_y), fill=(40, 95, 210, 255))

        # Left arm (pointing/gesturing)
        draw.line((cx - 28, 140 + bob_y, cx - 54, 152 + bob_y - wave_angle * 0.6), fill=(235, 242, 255, 255), width=7)
        draw.ellipse((cx - 60, 146 + bob_y - wave_angle * 0.6, cx - 48, 158 + bob_y - wave_angle * 0.6), fill=(95, 165, 255, 255))

        # Right arm (waving)
        draw.line((cx + 28, 140 + bob_y, cx + 56, 118 + bob_y + wave_angle), fill=(235, 242, 255, 255), width=7)
        draw.ellipse((cx + 50, 112 + bob_y + wave_angle, cx + 62, 124 + bob_y + wave_angle), fill=(95, 165, 255, 255))

        # Antenna on helmet
        ant_tip_y = 26 + bob_y
        draw.line((cx, 44 + bob_y, cx, ant_tip_y), fill=(180, 210, 255, 255), width=3)
        pulse = 180 + int(75 * math.sin(phase * 4.0))
        draw.ellipse((cx - 5, ant_tip_y - 5, cx + 5, ant_tip_y + 5), fill=(110, 230, 255, pulse))

        # Helmet outer shell
        draw.ellipse(
            (cx - 42, 42 + bob_y, cx + 42, 126 + bob_y),
            fill=(240, 246, 255, 255),
            outline=(110, 165, 255, 255),
            width=3,
        )
        # Dark glass visor
        draw.rounded_rectangle(
            (cx - 30, 58 + bob_y, cx + 30, 108 + bob_y),
            radius=16,
            fill=(14, 22, 44, 255),
            outline=(90, 200, 255, 200),
            width=2,
        )

        # Eyes inside visor
        if blink:
            draw.line((cx - 18, 78 + bob_y, cx - 8, 78 + bob_y), fill=(130, 235, 255, 255), width=3)
            draw.line((cx + 8, 78 + bob_y, cx + 18, 78 + bob_y), fill=(130, 235, 255, 255), width=3)
        else:
            draw.ellipse((cx - 17, 72 + bob_y, cx - 7, 84 + bob_y), fill=(130, 235, 255, 255))
            draw.ellipse((cx + 7, 72 + bob_y, cx + 17, 84 + bob_y), fill=(130, 235, 255, 255))

        # Talking equalizer bars on lower visor
        for b_i, bx in enumerate((-12, -4, 4, 12)):
            bh = 2 + int(abs(math.sin(t * 11.0 + b_i * 1.3)) * 6)
            draw.line((cx + bx, 98 + bob_y - bh, cx + bx, 98 + bob_y + bh), fill=(100, 220, 255, 220), width=3)

        img.save(frames_dir / f"m_{idx:04d}.png", "PNG")

    proc = subprocess.run(
        [
            ffmpeg_exe, "-y",
            "-framerate", str(fps),
            "-i", str(frames_dir / "m_%04d.png"),
            "-c:v", "png",
            "-pix_fmt", "rgba",
            str(out_mov),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    shutil.rmtree(frames_dir, ignore_errors=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed generating mascot mov:\n{proc.stderr[-800:]}")
    return out_mov
