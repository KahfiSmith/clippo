"""Build a bounded FFmpeg composition from an editor snapshot."""

from tempfile import TemporaryDirectory
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .editor import ASPECTS, Document
from .media import MP4_INPUT, run_encoder, run_media
from .title_text import GRAPHEMES, EmojiTitleFont, contains_emoji


def rect(layer, width, height):
    left, top = round(layer.x * width / 2) * 2, round(layer.y * height / 2) * 2
    right, bottom = round((layer.x + layer.w) * width / 2) * 2, round((layer.y + layer.h) * height / 2) * 2
    return left, top, right - left, bottom - top


def _wrap_title(text, font, limit):
    lines = []
    line = ""
    for word in text.split():
        combined = f"{line} {word}" if line else word
        if line and font.getlength(combined) > limit:
            lines.append(line)
            line = word
        else:
            line = combined
    if line:
        lines.append(line)
    return lines


def _compact_title(layer, w, h, resolution):
    result = Image.new("RGBA", (w, h))
    if not layer.text.strip():
        return result
    draw = ImageDraw.Draw(result)
    strip_width = int(w * .85)
    size_limit = max(8, min(round(layer.size * resolution / 720), h))
    for size in range(size_limit, 7, -1):
        font = ImageFont.load_default(size)
        pad_x, pad_y = max(1, round(size * .32)), max(1, round(size * .13))
        spacing = max(1, round(size * .18))
        limit = max(1, strip_width - 2 * pad_x)
        lines = _wrap_title(layer.text, font, limit)
        text = "\n".join(lines)
        left, top, right, bottom = draw.multiline_textbbox((0, 0), text, font=font, spacing=spacing)
        if len(lines) <= 2 and right - left <= limit and bottom - top + 2 * pad_y <= h:
            break
    else:
        # Very small editor layers can fit only an abbreviated title.
        text = " ".join(lines)
        while text and font.getlength(text + "…") > limit:
            text = text[:-1]
        if not text:
            return result
        text = text.rstrip() + "…"
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)

    ink_w, ink_h = right - left, bottom - top
    x, y = (w - ink_w) / 2, (h - ink_h) / 2
    alpha = round(layer.background_opacity * 255 / 100)
    if alpha:
        draw.rectangle((x - pad_x, y - pad_y, x + ink_w + pad_x, y + ink_h + pad_y), fill=(0, 0, 0, alpha))
    draw.multiline_text((x - left, y - top), text, fill=layer.color, font=font, spacing=spacing, align="center")
    return result


def _full_title_band(canvas, text, y, size, alpha):
    if alpha and (ink := text.getbbox()):
        padding = max(1, round(size * .26))
        ImageDraw.Draw(canvas).rectangle((0, y + ink[1] - padding, canvas.width - 1, y + ink[3] + padding - 1),
                                        fill=(0, 0, 0, alpha))


def _emoji_title(layer, w, h, resolution):
    compact = layer.background_style == "compact"
    full_width = layer.background_style == "full"
    alpha = round(layer.background_opacity * 255 / 100)
    result = Image.new("RGBA", (w, h), (0, 0, 0, 0 if compact or full_width else alpha))
    size_limit = min(round(layer.size * resolution / 720), h) if compact else min(layer.size, h // 2)
    for size in range(max(8, size_limit), 7, -1):
        font = EmojiTitleFont(size)
        pad_x = max(1, round(size * .32)) if compact else round(size * .4) if full_width else 0
        pad_y = max(1, round(size * .13)) if compact else 0
        limit = max(1, (int(w * .85) if compact else w) - 2 * pad_x)
        lines = _wrap_title(layer.text, font, limit) if compact else [layer.text]
        if size == 8 and (len(lines) > 2 or any(font.getlength(line) > limit for line in lines)):
            clusters = GRAPHEMES.findall(" ".join(layer.text.split()))
            while clusters and font.getlength("".join(clusters) + "…") > limit:
                clusters.pop()
            lines = ["".join(clusters).rstrip() + "…"]
        if not lines or len(lines) > 2 or any(font.getlength(line) > limit for line in lines):
            continue
        text = font.block(lines, layer.color, max(1, round(size * .18)))
        if text.width <= limit and text.height + 2 * pad_y <= h:
            x, y = (w - text.width) // 2, (h - text.height) // 2
            if compact and alpha:
                ImageDraw.Draw(result).rectangle((x - pad_x, y - pad_y, x + text.width + pad_x, y + text.height + pad_y),
                                                 fill=(0, 0, 0, alpha))
            elif full_width:
                _full_title_band(result, text, y, size, alpha)
            result.alpha_composite(text, (x, y))
            break
    return result


def graphics_file(file, layer, w, h, images, *, resolution=720):
    if layer.kind == "image":
        with Image.open(images[layer.asset_id]) as source:
            image = source.convert("RGBA")
            if layer.fit == "cover":
                result = ImageOps.fit(image, (w, h), centering=(layer.anchor_x, layer.anchor_y))
            else:
                result = Image.new("RGBA", (w, h))
                thumb = ImageOps.contain(image, (w, h))
                result.paste(thumb, ((w - thumb.width) // 2, (h - thumb.height) // 2))
    elif contains_emoji(layer.text):
        result = _emoji_title(layer, w, h, resolution)
    elif layer.background_style == "compact":
        result = _compact_title(layer, w, h, resolution)
    else:
        alpha = round(layer.background_opacity * 255 / 100)
        full_width = layer.background_style == "full"
        result = Image.new("RGBA", (w, h), (0, 0, 0, 0 if full_width else alpha))
        text = Image.new("RGBA", (w, h)) if full_width and alpha else result
        width = max(1, w - 2 * round(layer.size * .4)) if full_width else w
        size = max(10, min(layer.size, h // 2, int(width / max(1, len(layer.text)) * 1.55)))
        ImageDraw.Draw(text).text((w // 2, h // 2), layer.text, fill=layer.color,
                                  font=ImageFont.load_default(size), anchor="mm")
        if text is not result:
            _full_title_band(result, text, 0, size, alpha)
            result.alpha_composite(text)
    result.save(file, compress_level=1)


def render(
    source, output, heartbeat, start_ms, duration_ms, data, images,
    caption_track=None, resolution=720, *, frame_ms=None, report=None, crop_x_expr=None,
):
    document = Document.model_validate(data)
    width, height = (round(side * resolution / 720 / 2) * 2 for side in ASPECTS[document.aspect])
    with TemporaryDirectory(prefix="composition-", dir=output.parent) as temporary:
        args = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
            "-filter_complex_threads", "1", "-ss", f"{(start_ms + (frame_ms or 0)) / 1000:.3f}",
            *MP4_INPUT, "-threads", "2", "-i", str(source),
        ]
        graph = [f"color=c=0x{document.background[1:]}:s={width}x{height}:r=30[base]"]
        video_count = sum(layer.kind == "video" for layer in document.layers)
        branches = "".join(f"[video{i}]" for i in range(video_count))
        graph.append("[0:v:0]fps=30" + (f",split={video_count}" if video_count > 1 else "") + branches)
        background, video_index, input_index = "base", 0, 1
        for index, layer in enumerate(document.layers):
            if frame_ms is not None and layer.kind != "video" and not (
                layer.start_ms <= frame_ms < (layer.end_ms or duration_ms)
            ):
                continue
            left, top, w, h = rect(layer, width, height)
            foreground = f"layer{index}"
            result = f"canvas{index}"
            enable = ""
            if layer.kind == "video":
                style = "increase" if layer.fit == "cover" else "decrease"
                scaled_w, scaled_h = max(2, round(w * layer.zoom / 2) * 2), max(2, round(h * layer.zoom / 2) * 2)
                x_crop = crop_x_expr if (video_index == 0 and crop_x_expr) else f"(iw-ow)*{layer.anchor_x}"
                graph.append(
                    f"[video{video_index}]scale={scaled_w}:{scaled_h}:force_original_aspect_ratio={style}:"
                    f"force_divisible_by=2:reset_sar=1,crop=w='min(iw,{w})':h='min(ih,{h})':"
                    f"x='{x_crop}':y='(ih-oh)*{layer.anchor_y}'[{foreground}]"
                )
                video_index += 1
                x, y = f"{left}+({w}-overlay_w)*{layer.anchor_x}", f"{top}+({h}-overlay_h)*{layer.anchor_y}"
            else:
                file = Path(temporary) / f"layer-{index}.png"
                graphics_file(file, layer, w, h, images, resolution=resolution)
                args.extend(["-loop", "1", "-framerate", "30", "-i", str(file)])
                foreground = f"{input_index}:v:0"
                input_index += 1
                x, y = str(left), str(top)
                start, stop = layer.start_ms / 1000, min(layer.end_ms or duration_ms, duration_ms) / 1000
                if frame_ms is None:
                    enable = f":enable='gte(t,{start})*lt(t,{stop})'"
            graph.append(f"[{background}][{foreground}]overlay=x='{x}':y='{y}':eof_action=pass{enable}[{result}]")
            background = result
        if caption_track is not None:
            track = str(caption_track(Path(temporary), width, height))
            args.extend(["-f", "concat", "-safe", "0", "-i", track] if frame_ms is None
                        else ["-loop", "1", "-framerate", "30", "-i", track])
            graph.append(f"[{background}][{input_index}:v:0]overlay=0:0:eof_action=pass[captions]")
            background = "captions"
        composition = [*args, "-filter_complex", ";".join(graph), "-map", f"[{background}]"]
        if frame_ms is not None:
            run_media([*composition, "-frames:v", "1", "-an", "-c:v", "png", "-threads:v", "1",
                       "-f", "image2", "-update", "1", str(output)], heartbeat, 15)
            return
        run_encoder([
            *composition, "-map", "0:a:0?", "-map_metadata", "-1", "-t", f"{duration_ms / 1000:.3f}",
            "-c:v", "libx264", "-threads:v", "2", "-preset", "veryfast", "-crf", "20",
            "-maxrate", "16M", "-bufsize", "32M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(output),
        ], heartbeat, max(120, min(7200, duration_ms // 1000 * 8)), output, duration_ms, report)
