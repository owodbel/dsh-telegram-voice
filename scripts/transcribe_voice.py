#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local offline transcription of Telegram voice notes with Vosk.

Only the Python standard library is required. ffmpeg is used to decode OGG/Opus
(and other ffmpeg-supported formats) to 16 kHz mono PCM. On first launch the
script downloads the pinned Vosk wheel and the small Russian model into a cache.
Audio never leaves the machine; network is used only to fetch those two files.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import io
import json
import locale
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import wave
import zipfile
from ctypes import wintypes
from pathlib import Path

VERSION = "0.1.0"

# Pinned third-party artifacts (not included in this repository).
VOSK_VERSION = "0.3.45"
VOSK_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/c0/4c/"
    "deb0861f7da9696f8a255f1731bb73e9412cca29c4b3888a3fcb2a930a59/"
    "vosk-0.3.45-py3-none-win_amd64.whl"
)
VOSK_WHEEL_SHA256 = "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac"

MODEL_NAME = "vosk-model-small-ru-0.22"
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip"
MODEL_SHA256 = "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4"

REQUIRED_DLLS = (
    "libvosk.dll",
    "libgcc_s_seh-1.dll",
    "libstdc++-6.dll",
    "libwinpthread-1.dll",
)


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def configure_stdio() -> None:
    """Make Russian transcripts printable even in a redirected Windows console."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def default_cache_dir() -> Path:
    env = os.environ.get("DSH_TELEGRAM_VOICE_CACHE")
    if env:
        return Path(env).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "dsh-telegram-voice"
        return Path.home() / ".cache" / "dsh-telegram-voice"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "dsh-telegram-voice"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "dsh-telegram-voice"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, destination: Path, expected_sha256: str) -> Path:
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        actual = sha256_file(destination)
        if actual != expected_sha256:
            raise RuntimeError(
                f"Checksum mismatch for cached {destination.name}: "
                f"expected {expected_sha256}, got {actual}. Delete the file and retry."
            )
        return destination

    partial = destination.with_suffix(destination.suffix + ".part")
    log(f"Downloading {url}")
    request = urllib.request.Request(
        url, headers={"User-Agent": f"dsh-telegram-voice/{VERSION}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response, partial.open("wb") as fh:
            shutil.copyfileobj(response, fh, 1024 * 256)
        actual = sha256_file(partial)
        if actual != expected_sha256:
            raise RuntimeError(
                f"Checksum mismatch for downloaded {destination.name}: "
                f"expected {expected_sha256}, got {actual}."
            )
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)
    return destination


def safe_extract(zip_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    base = destination.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        for name in archive.namelist():
            target = (destination / name).resolve()
            if target != base and base not in target.parents:
                raise RuntimeError(f"Unsafe path in archive: {name!r}")
        archive.extractall(destination)


def ensure_engine(cache_dir: Path) -> Path:
    engine_dir = cache_dir / f"vosk-{VOSK_VERSION}"
    dll_dir = engine_dir / "vosk"
    if all((dll_dir / name).exists() for name in REQUIRED_DLLS):
        return dll_dir

    wheel_path = cache_dir / f"vosk-{VOSK_VERSION}-py3-none-win_amd64.whl"
    wheel = download(VOSK_WHEEL_URL, wheel_path, VOSK_WHEEL_SHA256)
    if not all((dll_dir / name).exists() for name in REQUIRED_DLLS):
        safe_extract(wheel, engine_dir)
    missing = [name for name in REQUIRED_DLLS if not (dll_dir / name).exists()]
    if missing:
        raise RuntimeError(f"Vosk wheel is incomplete, missing: {missing}")
    return dll_dir


def ensure_model(cache_dir: Path) -> Path:
    model_dir = cache_dir / MODEL_NAME
    needed = (model_dir / "am" / "final.mdl", model_dir / "conf" / "model.conf",
              model_dir / "graph" / "HCLr.fst", model_dir / "graph" / "Gr.fst")
    if all(path.exists() for path in needed):
        return model_dir

    archive_path = cache_dir / f"{MODEL_NAME}.zip"
    archive = download(MODEL_URL, archive_path, MODEL_SHA256)
    if not all(path.exists() for path in needed):
        safe_extract(archive, cache_dir)
    if not all(path.exists() for path in needed):
        raise RuntimeError("Vosk model is incomplete after extraction.")
    return model_dir


def windows_short_path(path: Path) -> str | None:
    """Fallback for non-ASCII paths that the legacy Vosk C API cannot open."""
    try:
        fn = ctypes.windll.kernel32.GetShortPathNameW
        fn.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        fn.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = fn(str(path), buffer, len(buffer))
        if length:
            return buffer.value
    except Exception:
        pass
    return None


def path_candidates(path: Path) -> list[bytes]:
    """Vosk on Windows passes narrow strings to C++; try ANSI and UTF-8 variants."""
    texts = []
    short = windows_short_path(path)
    if short:
        texts.append(short)
    texts.append(str(path))

    candidates: list[bytes] = []
    encodings = [locale.getpreferredencoding(False), "cp1251", "utf-8"]
    for text in texts:
        for encoding in encodings:
            try:
                value = text.encode(encoding)
            except (UnicodeEncodeError, LookupError):
                continue
            if value not in candidates:
                candidates.append(value)
    return candidates


class VoskEngine:
    """Thin ctypes binding, so no pip packages are needed."""

    def __init__(self, dll_dir: Path, model_dir: Path):
        if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64"):
            raise RuntimeError("dsh-telegram-voice 0.1.0 supports Windows x64 only.")

        dll_dir = dll_dir.resolve()
        os.add_dll_directory(str(dll_dir))
        os.environ["PATH"] = str(dll_dir) + os.pathsep + os.environ.get("PATH", "")
        self.lib = ctypes.CDLL(str(dll_dir / "libvosk.dll"))
        self._configure_prototypes()
        self.lib.vosk_set_log_level(-1)

        self.model = None
        for encoded in path_candidates(model_dir.resolve()):
            handle = self.lib.vosk_model_new(encoded)
            if handle:
                self.model = handle
                break
        if not self.model:
            raise RuntimeError(
                "Vosk could not open the model. Try a cache/model path containing only ASCII characters."
            )
        self.recognizer = self.lib.vosk_recognizer_new(self.model, 16000.0)
        if not self.recognizer:
            self.lib.vosk_model_free(self.model)
            self.model = None
            raise RuntimeError("Vosk could not create a recogniser.")

    def _configure_prototypes(self) -> None:
        lib = self.lib
        lib.vosk_model_new.argtypes = [ctypes.c_char_p]
        lib.vosk_model_new.restype = ctypes.c_void_p
        lib.vosk_model_free.argtypes = [ctypes.c_void_p]
        lib.vosk_recognizer_new.argtypes = [ctypes.c_void_p, ctypes.c_float]
        lib.vosk_recognizer_new.restype = ctypes.c_void_p
        lib.vosk_recognizer_free.argtypes = [ctypes.c_void_p]
        lib.vosk_recognizer_accept_waveform.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int
        ]
        lib.vosk_recognizer_accept_waveform.restype = ctypes.c_int
        lib.vosk_recognizer_result.argtypes = [ctypes.c_void_p]
        lib.vosk_recognizer_result.restype = ctypes.c_char_p
        lib.vosk_recognizer_final_result.argtypes = [ctypes.c_void_p]
        lib.vosk_recognizer_final_result.restype = ctypes.c_char_p
        lib.vosk_set_log_level.argtypes = [ctypes.c_int]

    def transcribe_wav(self, wav_bytes: bytes) -> list[str]:
        segments: list[str] = []
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (1, 16000, 2):
                raise RuntimeError("Expected 16 kHz mono 16-bit PCM WAV.")
            frames = wav.readframes(wav.getnframes())

        # 8000 bytes = 0.25 s at 16 kHz / 16 bit; keep chunks aligned to sample size.
        for offset in range(0, len(frames), 8000):
            chunk = frames[offset:offset + 8000]
            if self.lib.vosk_recognizer_accept_waveform(self.recognizer, chunk, len(chunk)):
                result = json.loads(self.lib.vosk_recognizer_result(self.recognizer).decode("utf-8"))
                text = " ".join(result.get("text", "").split())
                if text:
                    segments.append(text)

        final = json.loads(self.lib.vosk_recognizer_final_result(self.recognizer).decode("utf-8"))
        text = " ".join(final.get("text", "").split())
        if text:
            segments.append(text)
        return segments

    def close(self) -> None:
        if getattr(self, "recognizer", None):
            self.lib.vosk_recognizer_free(self.recognizer)
            self.recognizer = None
        if getattr(self, "model", None):
            self.lib.vosk_model_free(self.model)
            self.model = None

    def __enter__(self) -> "VoskEngine":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def wav_is_16k_mono(wav_path: Path) -> bool:
    try:
        with wave.open(str(wav_path), "rb") as wav:
            return (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) == (1, 16000, 2)
    except Exception:
        return False


def load_wav(audio_path: Path) -> bytes:
    """Return 16 kHz mono 16-bit PCM WAV bytes. ffmpeg pipes WAV through memory."""
    if audio_path.suffix.lower() == ".wav" and wav_is_16k_mono(audio_path):
        return audio_path.read_bytes()

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not found in PATH. Install ffmpeg and reopen the terminal.")
    completed = subprocess.run(
        [ffmpeg, "-y", "-nostdin", "-loglevel", "error", "-i", str(audio_path),
         "-vn", "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
         "-f", "wav", "pipe:1"],
        capture_output=True,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg could not decode the audio: {detail}")
    if not completed.stdout:
        raise RuntimeError("ffmpeg returned no audio data.")
    return completed.stdout


def format_text(segments: list[str], raw: bool = False) -> str:
    raw_text = " ".join(" ".join(seg.split()) for seg in segments if seg.strip())
    if raw or not raw_text:
        return raw_text
    parts = [seg[:1].upper() + seg[1:] for seg in segments if seg.strip()]
    text = ". ".join(parts)
    if text[-1] not in ".!?…":
        text += "."
    return text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transcribe a Telegram voice note (or any ffmpeg-readable audio) locally with Vosk.",
    )
    parser.add_argument("audio", type=Path, help="path to the saved voice message (.ogg/.oga/.opus/.wav/...)")
    parser.add_argument("--cache-dir", type=Path, default=None,
                        help="cache for the Vosk engine and model (or env DSH_TELEGRAM_VOICE_CACHE)")
    parser.add_argument("--model-dir", type=Path, default=None,
                        help="use an already extracted Vosk model instead of downloading the small Russian model")
    parser.add_argument("--raw", action="store_true",
                        help="print lowercase raw Vosk text without pause-based punctuation")
    parser.add_argument("--json", action="store_true", help="print a JSON object")
    parser.add_argument("--out", type=Path, default=None, help="also write the transcript to a UTF-8 text file")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    args = build_parser().parse_args(argv)
    audio_path = args.audio.expanduser()
    if not audio_path.is_file():
        log(f"Audio file not found: {audio_path}")
        return 2
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64"):
        log("ERROR: dsh-telegram-voice 0.1.0 supports Windows x64 only.")
        return 2

    cache_dir = (args.cache_dir.expanduser() if args.cache_dir else default_cache_dir()).resolve()
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        if args.model_dir:
            model_dir = args.model_dir.expanduser().resolve()
            if not (model_dir / "am" / "final.mdl").exists():
                raise RuntimeError(f"Not a Vosk model directory: {model_dir}")
        else:
            dll_dir = ensure_engine(cache_dir)
            model_dir = ensure_model(cache_dir)
        if args.model_dir:
            # engine still comes from the cache; only the model is user-supplied
            dll_dir = ensure_engine(cache_dir)

        wav_bytes = load_wav(audio_path)
        with VoskEngine(dll_dir, model_dir) as engine:
            segments = engine.transcribe_wav(wav_bytes)
    except Exception as exc:
        log(f"ERROR: {exc}")
        if not args.cache_dir:
            log("If the default cache is not writable, retry with --cache-dir inside your workspace.")
        return 1

    raw_text = format_text(segments, raw=True)
    display = format_text(segments, raw=args.raw)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(display + ("\n" if display else ""), encoding="utf-8")

    if args.json:
        print(json.dumps({
            "engine": f"vosk {VOSK_VERSION}",
            "model": args.model_dir.name if args.model_dir else MODEL_NAME,
            "segments": segments,
            "raw_text": raw_text,
            "text": display,
        }, ensure_ascii=False, indent=2))
    else:
        print(display)

    return 0 if display else 3


if __name__ == "__main__":
    raise SystemExit(main())
