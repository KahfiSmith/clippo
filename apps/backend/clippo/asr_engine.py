"""Run a local or cached Faster-Whisper model in a cancellable child process."""

import contextlib
import json
import os
import subprocess
import sys
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from .media import MP4_INPUT
from .transcripts import MAX_SEGMENTS, MAX_TRANSCRIPT_BYTES, MAX_WORDS


def main():
    path, model, duration_arg = sys.argv[1:]
    duration = int(duration_arg)
    is_local = Path(model).is_dir()
    if is_local:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    with contextlib.redirect_stdout(sys.stderr):
        import numpy as np
        from faster_whisper import WhisperModel

        whisper = WhisperModel(model, device="cpu", compute_type="int8", local_files_only=is_local)
        segments = []
        word_count = 0
        with TemporaryDirectory(prefix="clippo-asr-") as folder:
            for offset in range(0, duration, 300_000):
                audio_file = Path(folder) / "audio.wav"
                subprocess.run([
                    "ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{offset / 1000:.3f}",
                    *MP4_INPUT, "-i", path, "-t", f"{min(300_000, duration - offset) / 1000:.3f}",
                    "-map", "0:a:0", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(audio_file),
                ], check=True, timeout=180)
                with wave.open(str(audio_file), "rb") as audio:
                    samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(np.float32)
                samples /= 32768
                groups, _ = whisper.transcribe(samples, word_timestamps=True, vad_filter=True)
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
