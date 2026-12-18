"""Generate narration and synchronized subtitles through Edge TTS."""
import asyncio
import re
import textwrap
from pathlib import Path
from tempfile import TemporaryDirectory

import aiohttp
import edge_tts
from edge_tts.exceptions import EdgeTTSException, NoAudioReceived


def narration_segments(text: str):
    """Keep requests short and prefer to split at sentence boundaries."""
    current = ""
    for sentence in re.split(r"(?<=[.!?])\s+|\n\s*\n", text.strip()):
        for piece in textwrap.wrap(sentence, width=650, break_on_hyphens=False):
            if current and len(current) + len(piece) + 1 > 650:
                yield current
                current = ""
            current = f"{current} {piece}".strip()
    if current:
        yield current


async def synthesize_segment(text: str, voice: str, rate: str, index: int):
    delays = (2, 5, 10, 20, 40, 60, 60)
    for attempt in range(len(delays) + 1):
        audio = bytearray()
        boundaries = []
        try:
            communicate = edge_tts.Communicate(
                text=text, voice=voice, rate=rate, connect_timeout=15, receive_timeout=30,
            )
            async with asyncio.timeout(90):
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        audio.extend(chunk["data"])
                    elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                        boundaries.append(chunk)
            if not audio or not boundaries:
                raise NoAudioReceived("Edge TTS returned incomplete narration or subtitles")
            return audio, boundaries
        except (EdgeTTSException, aiohttp.ClientError, TimeoutError) as exc:
            if attempt == len(delays):
                raise RuntimeError(f"Edge TTS failed on narration segment {index} after {attempt + 1} attempts") from exc
            delay = delays[attempt]
            print(f"TTS segment {index}: {type(exc).__name__}, retry {attempt + 1}/{len(delays)} in {delay}s")
            await asyncio.sleep(delay)


async def synthesize_tts(text: str, voice: str, rate: str, mp3_out: Path, srt_out: Path) -> None:
    """Retry individual requests and only publish a complete MP3 and SRT pair."""
    submaker = edge_tts.SubMaker()
    with TemporaryDirectory(dir=mp3_out.parent) as temporary:
        audio_path = Path(temporary) / "narration.mp3"
        subtitle_path = Path(temporary) / "narration.srt"
        with audio_path.open("wb") as audio_file:
            for index, segment in enumerate(narration_segments(text), start=1):
                audio, boundaries = await synthesize_segment(segment, voice, rate, index)
                # Edge uses 48 kbit/s constant bitrate MP3 and 100 ns subtitle ticks.
                offset = audio_file.tell() * 8 * 10_000_000 // 48_000
                for boundary in boundaries:
                    submaker.feed({**boundary, "type": boundary["type"], "offset": boundary["offset"] + offset})
                audio_file.write(audio)
                await asyncio.sleep(0.35)
        if audio_path.stat().st_size == 0:
            raise ValueError("Narration text is empty")
        subtitle_path.write_text(submaker.get_srt(), encoding="utf-8")
        subtitle_path.replace(srt_out)
        audio_path.replace(mp3_out)
