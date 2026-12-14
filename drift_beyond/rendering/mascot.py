"""Generate expressive looping transparent Space & Deep-Sea Explorer Mascot overlays (.mov RGBA)."""

from __future__ import annotations


import math
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

OCEAN_THEME_KEYWORDS = (
    "ocean", "deep sea", "deep-sea", "midnight zone", "mariana", "trench",
    "point nemo", "bioluminescen", "hydrothermal", "anglerfish", "bloop",
    "seafloor", "underwater", "abyss", "whale", "squid", "coral",
)


def detect_mascot_theme(data: dict) -> str:
    """Return 'ocean' for deep-sea/ocean episodes or 'space' for space episodes."""
    explicit = str(data.get("mascot_theme", "")).strip().lower()
    if explicit in ("ocean", "space"):
        return explicit
    haystack = " ".join([
        str(data.get("title", "")),
        str(data.get("description", "")),
        " ".join(str(t) for t in data.get("tags", [])),
    ]).lower()
    if any(kw in haystack for kw in OCEAN_THEME_KEYWORDS):
        return "ocean"
    return "space"


def _clamp_u8(val: float) -> int:
    return max(0, min(255, int(round(val))))


def ensure_space_mascot(
    ffmpeg_exe: str,
    cache_dir: Path,
    size: int = 320,
    theme: str = "space",
) -> Path:
    """
    Create a cached 8-second looping RGBA .mov of an expressive storytelling mascot
    ('space' astronaut or 'ocean' deep-sea diver) that glides across its stage,
    points toward the documentary, inspects a holo/sonar pad, blinks, and narrates.
    """
    theme = "ocean" if theme == "ocean" else "space"
    out_mov = cache_dir / (
        "deep_sea_mascot_v2_8s.mov" if theme == "ocean" else "space_mascot_v2_8s.mov"
    )
    if out_mov.is_file() and out_mov.stat().st_size > 20_000:
        return out_mov

    cache_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = cache_dir / f"_mascot_frames_{theme}"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)

    fps = 30
    duration_sec = 8
    total_frames = fps * duration_sec
    base_cx = size // 2 + 12

    # Palette per theme
    if theme == "ocean":
        glow_rgb = (40, 210, 220)
        suit_fill = (28, 118, 138, 255)
        suit_outline = (110, 235, 240, 255)
        accent_fill = (255, 185, 65, 255)
        helmet_fill = (205, 160, 75, 255)
        helmet_outline = (255, 215, 120, 255)
        visor_fill = (10, 28, 42, 255)
        eye_rgb = (120, 255, 230)
        eq_rgb = (255, 205, 95)
        pack_fill = (45, 78, 92, 240)
    else:
        glow_rgb = (70, 145, 255)
        suit_fill = (235, 242, 255, 255)
        suit_outline = (110, 165, 255, 255)
        accent_fill = (95, 165, 255, 255)
        helmet_fill = (240, 246, 255, 255)
        helmet_outline = (110, 165, 255, 255)
        visor_fill = (14, 22, 44, 255)
        eye_rgb = (130, 235, 255)
        eq_rgb = (100, 220, 255)
        pack_fill = (65, 82, 115, 240)

    for idx in range(total_frames):
        t = idx / fps
        phase = 2.0 * math.pi * (idx / total_frames)

        # Smooth figure-8 glide so the mascot actively floats/swims across the corner stage
        cx = base_cx + math.sin(phase) * 26.0
        bob_y = 26.0 + math.sin(phase * 2.0) * 11.0
        blink = (idx % 95) in (88, 89, 90) or (idx % 190) in (95, 96)

        # 3 storytelling beats across the 8s loop:
        # 0.0 - 3.0s: Pointing left toward the documentary & glancing left
        # 3.0 - 5.8s: Holding glowing holo/sonar pad & nodding
        # 5.8 - 8.0s: Friendly presenter wave toward viewer
        if t < 3.0:
            beat = "point"
            beat_p = math.sin(math.pi * (t / 3.0))
            eye_shift_x = -4.0 * beat_p
        elif t < 5.8:
            beat = "pad"
            beat_p = math.sin(math.pi * ((t - 3.0) / 2.8))
            eye_shift_x = -1.5 * beat_p
        else:
            beat = "wave"
            beat_p = math.sin(math.pi * ((t - 5.8) / 2.2))
            eye_shift_x = 1.5 * beat_p

        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Soft ambient glow behind mascot
        glow_r = 78 + int(5 * math.sin(phase * 2.0))
        draw.ellipse(
            (cx - glow_r, 128 + bob_y - glow_r, cx + glow_r, 128 + bob_y + glow_r),
            fill=(*glow_rgb, 26),
        )

        if theme == "ocean":
            # Sweeping headlamp beam pointing left toward the documentary footage
            beam_sweep = math.sin(phase * 2.0) * 14.0
            draw.polygon(
                [
                    (cx - 32, 62 + bob_y),
                    (cx - 145, 22 + bob_y + beam_sweep),
                    (cx - 145, 112 + bob_y + beam_sweep),
                ],
                fill=(130, 245, 255, 34),
            )
            # Rising oxygen bubbles
            for b_idx in range(4):
                b_prog = ((t / 2.6) + b_idx * 0.25) % 1.0
                bx = cx + 18 + math.sin(b_prog * 7.0 + b_idx) * 10.0
                by = (60 + bob_y) - b_prog * 75.0
                br = 3 + (b_idx % 2)
                alpha = _clamp_u8((1.0 - b_prog) * 180)
                if by > 4:
                    draw.ellipse((bx - br, by - br, bx + br, by + br), outline=(180, 250, 255, alpha), width=2)
        else:
            # Gentle thruster glow under jetpack & drifting star motes
            thruster_h = 14 + int(abs(math.sin(t * 9.0)) * 10)
            draw.polygon(
                [(cx - 26, 188 + bob_y), (cx - 14, 188 + bob_y), (cx - 20, 188 + bob_y + thruster_h)],
                fill=(110, 220, 255, 145),
            )
            draw.polygon(
                [(cx + 14, 188 + bob_y), (cx + 26, 188 + bob_y), (cx + 20, 188 + bob_y + thruster_h)],
                fill=(110, 220, 255, 145),
            )

        # Backpack / Oxygen tank
        draw.rounded_rectangle(
            (cx - 40, 128 + bob_y, cx + 40, 188 + bob_y),
            radius=12,
            fill=pack_fill,
            outline=suit_outline,
            width=2,
        )

        # Animated legs (swimming kick for ocean, floating stride for space)
        leg_freq = 4.0 if theme == "ocean" else 2.0
        leg_swing = math.sin(phase * leg_freq) * (9.0 if theme == "ocean" else 6.0)
        draw.line((cx - 14, 192 + bob_y, cx - 18, 228 + bob_y + leg_swing), fill=suit_fill, width=8)
        draw.line((cx + 14, 192 + bob_y, cx + 18, 228 + bob_y - leg_swing), fill=suit_fill, width=8)
        if theme == "ocean":
            # Flippers
            draw.polygon(
                [
                    (cx - 24, 224 + bob_y + leg_swing),
                    (cx - 8, 224 + bob_y + leg_swing),
                    (cx - 32, 238 + bob_y + leg_swing),
                ],
                fill=accent_fill,
            )
            draw.polygon(
                [
                    (cx + 8, 224 + bob_y - leg_swing),
                    (cx + 24, 224 + bob_y - leg_swing),
                    (cx + 32, 238 + bob_y - leg_swing),
                ],
                fill=accent_fill,
            )
        else:
            draw.rounded_rectangle((cx - 28, 222 + bob_y + leg_swing, cx - 10, 234 + bob_y + leg_swing), radius=4, fill=accent_fill)
            draw.rounded_rectangle((cx + 10, 222 + bob_y - leg_swing, cx + 28, 234 + bob_y - leg_swing), radius=4, fill=accent_fill)

        # Torso suit
        draw.rounded_rectangle(
            (cx - 28, 124 + bob_y, cx + 28, 196 + bob_y),
            radius=16,
            fill=suit_fill,
            outline=suit_outline,
            width=3,
        )
        draw.ellipse((cx - 10, 146 + bob_y, cx + 10, 166 + bob_y), fill=accent_fill)

        # Expressive arms per storytelling beat
        if beat == "point":
            # Left arm extends clearly to the left to present the documentary scene
            px = cx - 48 - 22 * beat_p
            py = 132 + bob_y - 12 * beat_p
            draw.line((cx - 28, 140 + bob_y, px, py), fill=suit_fill, width=7)
            draw.ellipse((px - 7, py - 7, px + 7, py + 7), fill=accent_fill)
            if beat_p > 0.35:
                ring_r = 9 + int(6 * math.sin(t * 7.0))
                draw.ellipse((px - ring_r, py - ring_r, px + ring_r, py + ring_r), outline=(*eye_rgb, 140), width=2)
            # Right arm relaxed at side
            rx, ry = cx + 48, 162 + bob_y + math.sin(phase * 2.0) * 6.0
            draw.line((cx + 28, 140 + bob_y, rx, ry), fill=suit_fill, width=7)
            draw.ellipse((rx - 6, ry - 6, rx + 6, ry + 6), fill=accent_fill)
        elif beat == "pad":
            # Both hands hold up a glowing holo/sonar pad in front
            pad_x = cx - 44
            pad_y = 136 + bob_y - 6 * beat_p
            draw.line((cx - 28, 142 + bob_y, pad_x, pad_y + 12), fill=suit_fill, width=7)
            draw.line((cx + 28, 142 + bob_y, pad_x + 28, pad_y + 16), fill=suit_fill, width=7)
            draw.rounded_rectangle((pad_x - 16, pad_y - 10, pad_x + 24, pad_y + 18), radius=6, fill=(10, 26, 48, 235), outline=(*eye_rgb, 240), width=2)
            scan_y = pad_y - 4 + ((t * 18.0) % 16.0)
            draw.line((pad_x - 10, scan_y, pad_x + 18, scan_y), fill=(*eq_rgb, 220), width=2)
        else:
            # Friendly wave with right arm, gentle gesture with left arm
            wave_ang = math.sin(t * 9.0) * 16.0
            lx, ly = cx - 50, 152 + bob_y - wave_ang * 0.3
            rx, ry = cx + 56, 110 + bob_y + wave_ang
            draw.line((cx - 28, 140 + bob_y, lx, ly), fill=suit_fill, width=7)
            draw.ellipse((lx - 6, ly - 6, lx + 6, ly + 6), fill=accent_fill)
            draw.line((cx + 28, 140 + bob_y, rx, ry), fill=suit_fill, width=7)
            draw.ellipse((rx - 6, ry - 6, rx + 6, ry + 6), fill=accent_fill)

        # Antenna / Headlamp on helmet
        if theme == "ocean":
            # Brass headlamp pod on forehead
            draw.rounded_rectangle((cx - 38, 52 + bob_y, cx - 22, 68 + bob_y), radius=5, fill=helmet_outline, outline=(90, 65, 20, 255), width=2)
            draw.ellipse((cx - 42, 54 + bob_y, cx - 32, 66 + bob_y), fill=(190, 255, 255, 255))
        else:
            ant_tip_y = 26 + bob_y
            draw.line((cx, 44 + bob_y, cx, ant_tip_y), fill=(180, 210, 255, 255), width=3)
            pulse = 180 + int(75 * math.sin(phase * 4.0))
            draw.ellipse((cx - 5, ant_tip_y - 5, cx + 5, ant_tip_y + 5), fill=(110, 230, 255, pulse))

        # Helmet outer shell
        draw.ellipse(
            (cx - 42, 42 + bob_y, cx + 42, 126 + bob_y),
            fill=helmet_fill,
            outline=helmet_outline,
            width=3,
        )
        # Visor / Diving porthole
        draw.rounded_rectangle(
            (cx - 30, 58 + bob_y, cx + 30, 108 + bob_y),
            radius=16,
            fill=visor_fill,
            outline=(*eye_rgb, 210),
            width=2,
        )

        # Expressive eyes tracking left/center
        if blink:
            draw.line((cx - 18 + eye_shift_x, 78 + bob_y, cx - 8 + eye_shift_x, 78 + bob_y), fill=(*eye_rgb, 255), width=3)
            draw.line((cx + 8 + eye_shift_x, 78 + bob_y, cx + 18 + eye_shift_x, 78 + bob_y), fill=(*eye_rgb, 255), width=3)
        else:
            draw.ellipse((cx - 17 + eye_shift_x, 72 + bob_y, cx - 7 + eye_shift_x, 84 + bob_y), fill=(*eye_rgb, 255))
            draw.ellipse((cx + 7 + eye_shift_x, 72 + bob_y, cx + 17 + eye_shift_x, 84 + bob_y), fill=(*eye_rgb, 255))

        # Dynamic talking equalizer bars
        for b_i, bx in enumerate((-15, -7, 0, 7, 15)):
            bh = 2 + int(abs(math.sin(t * 12.0 + b_i * 1.15)) * 7)
            draw.line((cx + bx, 98 + bob_y - bh, cx + bx, 98 + bob_y + bh), fill=(*eq_rgb, 235), width=3)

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
