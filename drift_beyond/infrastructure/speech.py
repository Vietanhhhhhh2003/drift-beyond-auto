"""Generate narration and synchronized subtitles through Edge TTS."""
import asyncio
import base64
import hashlib
import json
import re
import textwrap
from pathlib import Path
from tempfile import TemporaryDirectory

import aiohttp
import edge_tts
from edge_tts.exceptions import EdgeTTSException, IncompleteAudio, NoAudioReceived

from drift_beyond.infrastructure.runtime_state import atomic_json


def audio_ticks(size: int) -> int:
    """Edge MP3 is 48 kbit/s; subtitle offsets use 100 ns ticks."""
    return size * 8 * 10_000_000 // 48_000


def cached_segment(path: Path):
    """Ignore incomplete/corrupt checkpoints instead of assembling broken narration."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        audio = base64.b64decode(data["audio"], validate=True)
        boundaries = data["boundaries"]
        if (not audio or hashlib.sha256(audio).hexdigest() != data["sha256"]
                or not isinstance(boundaries, list) or not boundaries):
            return None
        for cue in boundaries:
            if (cue["type"] not in ("WordBoundary", "SentenceBoundary")
                    or not isinstance(cue["offset"], int) or cue["offset"] < 0
                    or not isinstance(cue["duration"], int) or cue["duration"] < 0
                    or not isinstance(cue["text"], str) or not cue["text"].strip()):
                return None
        return audio, boundaries
    except (OSError, ValueError, KeyError, TypeError):
        return None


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


async def synthesize_segment(text: str, voice: str, rate: str, index: int, *, cache_dir: Path | None = None):
    """Resume completed requests; retry and shorten failing requests with the same voice."""
    checkpoint = None
    if cache_dir is not None:
        key = hashlib.sha256(json.dumps([1, edge_tts.__version__, text, voice, rate]).encode()).hexdigest()
        checkpoint = cache_dir / f"{key}.json"
        if saved := cached_segment(checkpoint):
            return saved
    result = await request_segment(text, voice, rate, index, cache_dir=cache_dir)
    if checkpoint is not None:
        audio, boundaries = result
        atomic_json(checkpoint, {
            "audio": base64.b64encode(audio).decode("ascii"),
            "sha256": hashlib.sha256(audio).hexdigest(), "boundaries": boundaries,
        })
    return result


async def request_segment(text: str, voice: str, rate: str, index: int, *, cache_dir: Path | None = None):
    # edge-tts also retries early WebSocket closes twice within each attempt.
    delays = (2, 5, 10)
    for attempt in range(len(delays) + 1):
        audio = bytearray()
        boundaries = []
        try:
            communicate = edge_tts.Communicate(
                text=text, voice=voice, rate=rate, boundary="SentenceBoundary",
                connect_timeout=15, receive_timeout=30,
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
                # A smaller request can succeed when a full request repeatedly drops.
                # Bound recursion and never omit text or silently change voices.
                if isinstance(exc, (NoAudioReceived, IncompleteAudio)) and len(text) > 160:
                    spaces = [match.start() for match in re.finditer(r"\s+", text)
                              if len(text) // 4 <= match.start() <= len(text) * 3 // 4]
                    if spaces:
                        split = min(spaces, key=lambda pos: abs(pos - len(text) // 2))
                        print(f"TTS segment {index}: splitting failed request ({len(text)} characters)")
                        left_audio, left_cues = await synthesize_segment(
                            text[:split].strip(), voice, rate, index, cache_dir=cache_dir,
                        )
                        right_audio, right_cues = await synthesize_segment(
                            text[split:].strip(), voice, rate, index, cache_dir=cache_dir,
                        )
                        offset = audio_ticks(len(left_audio))
                        return left_audio + right_audio, left_cues + [
                            {**cue, "offset": cue["offset"] + offset} for cue in right_cues
                        ]
                raise RuntimeError(f"Edge TTS failed on narration segment {index} after {attempt + 1} attempts") from exc
            delay = delays[attempt]
            print(f"TTS segment {index}: {type(exc).__name__}, retry {attempt + 1}/{len(delays)} in {delay}s")
            await asyncio.sleep(delay)


async def synthesize_tts(text: str, voice: str, rate: str, mp3_out: Path, srt_out: Path) -> None:
    """Retry individual requests and only publish a complete MP3 and SRT pair."""
    submaker = edge_tts.SubMaker()
    cache_dir = mp3_out.with_suffix(".tts")
    with TemporaryDirectory(dir=mp3_out.parent) as temporary:
        audio_path = Path(temporary) / "narration.mp3"
        subtitle_path = Path(temporary) / "narration.srt"
        with audio_path.open("wb") as audio_file:
            for index, segment in enumerate(narration_segments(text), start=1):
                audio, boundaries = await synthesize_segment(segment, voice, rate, index, cache_dir=cache_dir)
                offset = audio_ticks(audio_file.tell())
                for boundary in boundaries:
                    submaker.feed({**boundary, "type": boundary["type"], "offset": boundary["offset"] + offset})
                audio_file.write(audio)
                await asyncio.sleep(0.35)
        if audio_path.stat().st_size == 0:
            raise ValueError("Narration text is empty")
        subtitle_path.write_text(submaker.get_srt(), encoding="utf-8")
        subtitle_path.replace(srt_out)
        audio_path.replace(mp3_out)
