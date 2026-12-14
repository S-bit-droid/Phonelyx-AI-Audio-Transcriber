"""Full-file preparation, adapted from the project's smoke-test notebook."""
import hashlib
import shutil
import subprocess
import wave
from pathlib import Path

MAX_BYTES = 100 * 1024 * 1024
MAX_SECONDS = 35 * 60
EXTENSIONS = {".wav", ".mp3", ".m4a"}


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(source, target):
    executable = shutil.which("ffmpeg")
    if not executable:
        import imageio_ffmpeg
        executable = imageio_ffmpeg.get_ffmpeg_exe()
    result = subprocess.run(
        [executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
         "-i", str(source), "-t", str(MAX_SECONDS + 1), "-map", "0:a:0", "-vn",
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(target)],
        capture_output=True, timeout=240,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError("This file could not be decoded as audio. Choose a valid MP3, WAV or M4A recording.")
    with wave.open(str(target), "rb") as wav:
        duration = wav.getnframes() / wav.getframerate()
    if not 0 < duration <= MAX_SECONDS:
        raise ValueError("Choose a nonempty recording no longer than 35 minutes.")
    return {"duration_seconds": duration, "source_sha256": digest(source),
            "prepared_sha256": digest(target), "sample_rate": 16000,
            "channels": 1, "source_offset_seconds": 0, "full_recording": True}
