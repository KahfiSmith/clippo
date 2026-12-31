"""Run a local or cached Faster-Whisper model in a cancellable child process."""

import argparse
import contextlib
import json
import os
import subprocess
import sys
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, get_args

from .media import MP4_INPUT
from .transcripts import MAX_SEGMENTS, MAX_TRANSCRIPT_BYTES, MAX_WORDS

AsrLanguage = Literal["id"]
ASR_PROFILE = "word-timing-v2"


def asr_command(path: Path, model: str, duration_ms: int, language: AsrLanguage | None = None) -> list[str]:
    command = [sys.executable, "-m", "clippo.asr_engine", str(path), model, str(duration_ms)]
    if language:
        command.extend(["--language", language])
    return command


def extract_audio(path: str, output: Path, start_ms: int, duration_ms: int) -> None:
    subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{start_ms / 1000:.3f}",
        *MP4_INPUT, "-i", path, "-t", f"{duration_ms / 1000:.3f}", "-map", "0:a:0",
        # Preserve the video timeline when the audio stream starts late or has timestamp gaps.
        "-af", "aresample=16000:async=1:first_pts=0", "-ac", "1", "-c:a", "pcm_s16le", str(output),
    ], check=True, timeout=180)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("model")
    parser.add_argument("duration", type=int)
    parser.add_argument("--language", choices=get_args(AsrLanguage))
    args = parser.parse_args()
    path, model, duration = args.path, args.model, args.duration
    is_local = Path(model).is_dir()
    if is_local:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    with contextlib.redirect_stdout(sys.stderr):
        import numpy as np
        from faster_whisper import WhisperModel

        whisper = WhisperModel(model, device="cpu", compute_type="int8", local_files_only=is_local)
        language_options = {"language": args.language} if args.language else {}
        segments = []
        word_count = 0
        with TemporaryDirectory(prefix="clippo-asr-") as folder:
            for offset in range(0, duration, 300_000):
                audio_file = Path(folder) / "audio.wav"
                extract_audio(path, audio_file, offset, min(300_000, duration - offset))
                with wave.open(str(audio_file), "rb") as audio:
                    samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(np.float32)
                samples /= 32768
                groups, _ = whisper.transcribe(samples, word_timestamps=True, vad_filter=True, **language_options)
                for group in groups:
                    words = []
                    previous = offset
                    end_of_chunk = min(duration, offset + 300_000)
                    for token in group.words or ():
                        word = token.word.strip()
                        start = max(previous, offset + round(token.start * 1000))
                        end = min(end_of_chunk, offset + round(token.end * 1000))
                        if not word or start >= end:
                            continue
                        words.append({"text": word, "start_ms": start, "end_ms": end})
                        previous = end
                    if words:
                        segments.append({"start_ms": words[0]["start_ms"], "end_ms": words[-1]["end_ms"], "words": words})
                        word_count += len(words)
                    if len(segments) > MAX_SEGMENTS or word_count > MAX_WORDS:
                        raise ValueError("Transcription exceeds Clippo limits.")
    content = json.dumps({"schema_version": 1, "segments": segments}, ensure_ascii=False).encode()
    if len(content) > MAX_TRANSCRIPT_BYTES:
        raise ValueError("Transcription exceeds Clippo's byte limit.")
    sys.stdout.buffer.write(content)


if __name__ == "__main__":
    main()
