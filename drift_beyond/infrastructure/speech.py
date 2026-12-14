"""Edge TTS adapter with retry handling."""
import asyncio
from pathlib import Path
import edge_tts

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

