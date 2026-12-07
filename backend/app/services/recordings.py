"""Private call recordings. Files stay on disk and are never removed by a job."""
import os
import re
import uuid

from fastapi import HTTPException

from app.config import get_settings

RECORDING_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "uploads",
    "call-recordings",
)
SAFE_NAME = re.compile(r"^[a-f0-9]{32}\.(mp3|m4a|wav|ogg|webm)$")


def sniff_audio(content: bytes) -> tuple[str, str] | None:
    if content.startswith(b"ID3") or (
        len(content) >= 2 and content[0] == 0xFF and (content[1] & 0xE0) == 0xE0
    ):
        return ".mp3", "audio/mpeg"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WAVE":
        return ".wav", "audio/wav"
    if content.startswith(b"OggS"):
        return ".ogg", "audio/ogg"
    if content.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in content[:128]:
        return ".webm", "audio/webm"
    if len(content) >= 12 and content[4:8] == b"ftyp":
        brand = content[8:32]
        if b"M4A" in brand or b"mp42" in brand or b"M4B" in brand:
            return ".m4a", "audio/mp4"
    return None


def store_recording(content: bytes) -> tuple[str, str, str]:
    limit = int(get_settings().CALL_RECORDING_MAX_BYTES)
    if len(content) > limit:
        raise HTTPException(400, "File too large (max 25MB)")
    sniffed = sniff_audio(content)
    if not sniffed:
        raise HTTPException(400, "Only mp3, m4a, wav, ogg, or webm audio is allowed")
    ext, mime = sniffed
    filename = f"{uuid.uuid4().hex}{ext}"
    os.makedirs(RECORDING_DIR, exist_ok=True)
    path = os.path.join(RECORDING_DIR, filename)
    with open(path, "wb") as handle:
        handle.write(content)
    return filename, mime, path


async def _to_mp3(content: bytes) -> bytes | None:
    """Mono 32 kbps MP3 (about 0.25 MB a minute). None when ffmpeg is missing or fails."""
    import asyncio
    import shutil
    import tempfile

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    with tempfile.TemporaryDirectory(prefix="rec-") as tmp:
        src = os.path.join(tmp, "in")
        dst = os.path.join(tmp, "out.mp3")
        with open(src, "wb") as handle:
            handle.write(content)
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", src,
            "-ac", "1", "-ar", "16000", "-b:a", "32k", "-f", "mp3", dst,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            code = await asyncio.wait_for(proc.wait(), timeout=300)
        except asyncio.TimeoutError:
            proc.kill()
            return None
        if code != 0 or not os.path.isfile(dst):
            return None
        with open(dst, "rb") as handle:
            out = handle.read()
    return out if sniff_audio(out) == (".mp3", "audio/mpeg") else None


async def store_synced_recording(content: bytes) -> tuple[str, str, int]:
    """Keep a recording copied from Zoft. Converted to MP3 when it isn't one already."""
    sniffed = sniff_audio(content)
    if not sniffed:
        raise ValueError("Zoft sent something that is not mp3, m4a, wav, ogg or webm audio")
    ext, mime = sniffed
    if ext != ".mp3":
        small = await _to_mp3(content)
        if small:
            content, ext, mime = small, ".mp3", "audio/mpeg"
    filename = f"{uuid.uuid4().hex}{ext}"
    os.makedirs(RECORDING_DIR, exist_ok=True)
    with open(os.path.join(RECORDING_DIR, filename), "wb") as handle:
        handle.write(content)
    return filename, mime, len(content)


def recording_path(filename: str) -> str:
    name = os.path.basename(filename or "")
    if not SAFE_NAME.match(name):
        raise HTTPException(400, "Invalid file name")
    path = os.path.join(RECORDING_DIR, name)
    if not os.path.isfile(path):
        raise HTTPException(404, "Recording not found")
    return path
