#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
build_voice_prompts.py - Generate clean, normalized 8 kHz mono ITU-T G.711 mu-law
(.ulaw) voice status prompts for open-t23-dual (O-KAM QC6 / Ingenic T23N).

Uses local OS TTS (Windows System.Speech Zira en-US) -> 8000 Hz 16-bit mono WAV ->
silence trim + peak normalization + exact ITU-T G.711 mu-law encoding.
Zero proprietary vendor audio clips are copied.
"""
from __future__ import annotations

import hashlib
import pathlib
import struct
import subprocess
import tempfile
import wave

REPO = pathlib.Path(__file__).resolve().parent.parent
OUT_DIR = REPO / "overlay" / "usr" / "share" / "sounds"

PROMPTS: list[tuple[str, str]] = [
    ("ready",           "Camera ready."),
    ("setup_ap",        "Setup mode ready. Connect to Wi-Fi C C T V Setup T 23."),
    ("wifi_connecting", "Connecting to Wi-Fi."),
    ("wifi_connected",  "Wi-Fi connected."),
    ("wifi_failed",     "Wi-Fi connection failed."),
    ("reset_ok",        "Factory reset complete."),
    ("sd_updating",     "Updating firmware from S D card. Do not unplug power."),
    ("sd_ok",           "Firmware update complete. Rebooting."),
    ("sd_fail",         "Firmware update failed."),
    ("sd_ready",        "S D card ready."),
]


def pcm16_to_ulaw(pcm: int) -> int:
    bias = 0x84
    clip = 32635
    sign = 0x80 if pcm < 0 else 0x00
    mag = -pcm if pcm < 0 else pcm
    if mag > clip:
        mag = clip
    mag += bias
    exp = 7
    mask = 0x4000
    while (mag & mask) == 0 and exp > 0:
        exp -= 1
        mask >>= 1
    mant = (mag >> (exp + 3)) & 0x0F
    return (~(sign | (exp << 4) | mant)) & 0xFF


def synth_wav_windows(text: str, wav_path: pathlib.Path) -> None:
    wav_q = str(wav_path).replace("'", "''")
    txt_q = text.replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "try { $s.SelectVoice('Microsoft Zira Desktop') } catch {}; "
        "$s.Rate = 0; $s.Volume = 100; "
        "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo("
        "8000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
        "[System.Speech.AudioFormat.AudioChannel]::Mono); "
        f"$s.SetOutputToWaveFile('{wav_q}', $fmt); "
        f"$s.Speak('{txt_q}'); "
        "$s.SetOutputToNull(); $s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


def wav_to_trimmed_ulaw(wav_path: pathlib.Path) -> bytes:
    with wave.open(str(wav_path), "rb") as w:
        if w.getnchannels() != 1:
            raise RuntimeError(f"Expected mono, got {w.getnchannels()}")
        if w.getsampwidth() != 2:
            raise RuntimeError(f"Expected 16-bit, got {w.getsampwidth()}")
        if w.getframerate() != 8000:
            raise RuntimeError(f"Expected 8000 Hz, got {w.getframerate()}")
        raw = w.readframes(w.getnframes())

    samples = list(struct.unpack(f"<{len(raw)//2}h", raw))
    if not samples:
        raise RuntimeError(f"Empty audio from {wav_path}")

    # Trim leading/trailing silence (keep 40 ms = 320 samples padding)
    thresh = 250
    first = next((i for i, s in enumerate(samples) if abs(s) > thresh), 0)
    last = len(samples) - 1 - next((i for i, s in enumerate(reversed(samples)) if abs(s) > thresh), 0)
    pad = 320
    samples = samples[max(0, first - pad) : min(len(samples), last + pad + 1)]

    # Peak normalize to ~85% full scale (27500) so speech is crisp on the small camera speaker
    peak = max(abs(s) for s in samples) or 1
    gain = 27500.0 / peak
    norm = [max(-32767, min(32767, int(round(s * gain)))) for s in samples]

    # Pad to exact 20 ms T23 audio.ko fragment boundary (160 samples @ 8 kHz)
    rem = len(norm) % 160
    if rem:
        norm.extend([0] * (160 - rem))

    return bytes(pcm16_to_ulaw(s) for s in norm)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    sums = []
    with tempfile.TemporaryDirectory(prefix="t23_tts_") as td:
        tmp = pathlib.Path(td)
        for name, phrase in PROMPTS:
            wav = tmp / f"{name}.wav"
            synth_wav_windows(phrase, wav)
            ulaw = wav_to_trimmed_ulaw(wav)
            dst = OUT_DIR / f"{name}.ulaw"
            dst.write_bytes(ulaw)
            dur = len(ulaw) / 8000.0
            h = hashlib.sha256(ulaw).hexdigest()
            total_bytes += len(ulaw)
            sums.append(f"{h}  {name}.ulaw")
            print(f"  [TTS] {name:16s}.ulaw : {len(ulaw):6,d} B ({dur:4.2f}s @ 8kHz u-law)  \"{phrase}\"")

    (OUT_DIR / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")
    print(f"=== Generated {len(PROMPTS)} voice prompts in {OUT_DIR} ({total_bytes:,} B raw) ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
