"""Pure subtitle timing and formatting rules."""
import re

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



def format_yt_timestamp(seconds: float) -> str:
    total = int(seconds)
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

