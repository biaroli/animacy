"""PCM16 and WAV conversion for game audio and microphone input."""
from __future__ import annotations

import asyncio
import io
import shutil
import subprocess
import wave
from array import array

from animacy.engine.tts import AudioClip

MAX_AUDIO_BYTES = 16 * 1024 * 1024


def pcm_wav(pcm: bytes, rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    return buffer.getvalue()


def read_wav(wav: bytes) -> tuple[bytes, int]:
    """Decode a PCM WAV to signed little-endian, mono, 16-bit samples."""
    with wave.open(io.BytesIO(wav), "rb") as source:
        rate = source.getframerate()
        channels = source.getnchannels()
        width = source.getsampwidth()
        raw = source.readframes(source.getnframes())
    stride = channels * width
    if not 8000 <= rate <= 192000 or not stride or not raw or len(raw) % stride:
        raise ValueError("Invalid PCM WAV")
    if width == 2 and channels == 1:
        return raw, rate
    if width == 2 and channels == 2:
        samples = array("h", raw)
        return array("h", ((left + right) // 2 for left, right in zip(samples[::2], samples[1::2]))).tobytes(), rate
    if width == 1:
        samples = ((value - 128) << 8 for value in raw)
    else:
        shift = (width - 2) * 8
        samples = (int.from_bytes(raw[i:i + width], "little", signed=True) >> shift
                   for i in range(0, len(raw), width))
    mono = array("h", (sum(frame) // channels for frame in zip(*([samples] * channels))))
    return mono.tobytes(), rate


def resample(pcm: bytes, source_rate: int, target_rate: int) -> bytes:
    if source_rate == target_rate or not pcm:
        return pcm
    source = array("h", pcm)
    output = array("h")
    end = len(source) - 1
    for sample_index in range(max(1, round(len(source) * target_rate / source_rate))):
        left, fraction = divmod(sample_index * source_rate, target_rate)
        if left >= end:
            output.append(source[end])
        else:
            first, second = source[left], source[left + 1]
            output.append((first * (target_rate - fraction) + second * fraction) // target_rate)
    return output.tobytes()


def raw_sample_rate(format_name: str) -> int | None:
    name = format_name.lower()
    if name == "pcm":
        return 24000
    if name.startswith("pcm_") and name[4:].isdigit():
        rate = int(name[4:])
        if 8000 <= rate <= 192000:
            return rate
    return None


async def _decode_compressed(data: bytes, rate: int) -> bytes:
    binary = shutil.which("ffmpeg")
    if binary is None:
        raise ValueError("Compressed speech requires ffmpeg on PATH or a PCM/WAV provider output format")
    process = await asyncio.create_subprocess_exec(
        binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", "pipe:0", "-t", "120",
        "-f", "s16le", "-ac", "1", "-ar", str(rate), "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        pcm, _ = await asyncio.wait_for(process.communicate(data), 8)
        if process.returncode or not pcm:
            raise ValueError("ffmpeg could not decode the speech response")
        return pcm
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def decode_clip(data: bytes, output_format: str, rate: int) -> AudioClip:
    if not data or len(data) > MAX_AUDIO_BYTES:
        raise ValueError("Empty or oversized speech response")
    raw_rate = raw_sample_rate(output_format)
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        try:
            pcm, source_rate = await asyncio.to_thread(read_wav, data)
        except (wave.Error, EOFError) as error:
            raise ValueError("Speech service returned an incomplete WAV") from error
    elif raw_rate is not None:
        if len(data) % 2 or data.startswith((b'{"', b"<!DOCTYPE", b"<html")):
            raise ValueError("The provider returned invalid PCM audio")
        pcm, source_rate = data, raw_rate
    else:
        pcm, source_rate = await _decode_compressed(data, rate), rate
    pcm = await asyncio.to_thread(resample, pcm, source_rate, rate)
    if not pcm:
        raise ValueError("No audio samples in speech response")
    return AudioClip(pcm_wav(pcm, rate), rate, len(pcm) / (2 * rate))
