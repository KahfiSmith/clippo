"""Build a small seekable storyboard from the existing video proxy."""

from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from fastapi.responses import FileResponse
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from .db import Source
from .media import MP4_INPUT, MediaError, run_media

COUNT = 8
CELL = (128, 72)


def storyboard(proxy, duration_ms):
    strip = Image.new("RGB", (COUNT * CELL[0], CELL[1]), "#101116")
    for index in range(COUNT):
        at = min(duration_ms - 1, duration_ms * (index * 2 + 1) // (COUNT * 2))
        data = run_media([
            "ffmpeg", "-v", "error", "-nostdin", "-ss", f"{at / 1000:.3f}", *MP4_INPUT,
            "-i", str(proxy), "-map", "0:V:0", "-an", "-frames:v", "1",
            "-vf", "scale=128:72:force_original_aspect_ratio=decrease", "-threads", "1",
            "-c:v", "png", "-f", "image2pipe", "-",
        ], lambda: None, 5)
        if data:
            with Image.open(BytesIO(data)) as frame:
                strip.paste(ImageOps.pad(frame.convert("RGB"), CELL, color="#101116"),
                            (index * CELL[0], 0))
    return strip


def register(api, engine, settings):
    from .api import ApiError, ready_source_duration, required

    lock = Lock()

    @api.get("/sources/{id}/storyboard", response_class=FileResponse)
    def source_storyboard(id: str):
        with Session(engine) as db:
            source = required(db, Source, id)
            duration = ready_source_duration(source)
            proxy_id = source.proxy_id
        path = settings.media_path("thumbnails", proxy_id, ".jpg")
        if not path.is_file():
            with lock:
                if not path.is_file():
                    proxy = settings.media_path("proxies", proxy_id)
                    try:
                        strip = storyboard(proxy, duration)
                    except (MediaError, OSError) as exc:
                        raise ApiError(422, "storyboard_unavailable", "Timeline thumbnails could not be generated.") from exc
                    with NamedTemporaryFile(dir=path.parent, suffix=".jpg", delete=False) as draft:
                        stage = Path(draft.name)
                    try:
                        strip.save(stage, format="JPEG", quality=76)
                        stage.replace(path)
                    finally:
                        stage.unlink(missing_ok=True)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
