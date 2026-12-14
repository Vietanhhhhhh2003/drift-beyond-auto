"""Generate a royalty-free, calming deep-space ambient drone WAV track."""

from __future__ import annotations


import math
import struct
import wave
from pathlib import Path


def generate_space_ambient(out_path: Path, duration_sec: float, sample_rate: int = 22050) -> Path:
    """Synthesize a soft low-frequency ambient pad for background listening."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    total_samples = int(duration_sec * sample_rate)
    fade_samples = min(int(2.5 * sample_rate), total_samples // 4)

    # Warm A-minor / fifths harmonic drone (55 Hz, 82.41 Hz, 110 Hz, 164.81 Hz)
    freqs = [(55.0, 0.42), (82.41, 0.25), (110.0, 0.20), (164.81, 0.10)]
    two_pi = 2.0 * math.pi

    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)

        chunk_size = 4096
        for start in range(0, total_samples, chunk_size):
            end = min(start + chunk_size, total_samples)
            buf = bytearray()
            for i in range(start, end):
                t = i / sample_rate
                # Slow LFO breathing modulation
                lfo = 0.78 + 0.22 * math.sin(two_pi * 0.07 * t)
                val = 0.0
                for freq, amp in freqs:
                    val += amp * math.sin(two_pi * freq * t)
                val *= lfo * 0.35

                if i < fade_samples:
                    val *= i / max(1, fade_samples)
                elif i > total_samples - fade_samples:
                    val *= (total_samples - i) / max(1, fade_samples)

                sample = max(-32767, min(32767, int(val * 32767)))
                buf.extend(struct.pack("<h", sample))
            wf.writeframes(buf)

    return out_path
