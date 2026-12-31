"""Rasterize mixed title text and emoji with a shared baseline."""

from functools import cached_property, lru_cache
from itertools import groupby
from math import ceil, floor
from pathlib import Path

import regex
from PIL import Image, ImageDraw, ImageFont, ImageOps

ASSETS = Path(__file__).with_name("title_assets")
GRAPHEMES = regex.compile(r"\X")
EMOJI = regex.compile(r"[\p{Emoji_Presentation}\uFE0F\u20E3]")


def contains_emoji(text: str) -> bool:
    return EMOJI.search(text) is not None


def _run_kind(cluster: str) -> str:
    if cluster.rstrip("\ufe0f") == "😭":
        return "crying"
    return "emoji" if contains_emoji(cluster) else "text"


@lru_cache(maxsize=64)
def _crying_face(size: int) -> Image.Image:
    with Image.open(ASSETS / "crying-face.png") as source:
        rgba = source.convert("RGBA")
    return ImageOps.contain(rgba.crop(rgba.getbbox()), (size, size), Image.Resampling.LANCZOS)


class TitleFont:
    def __init__(self, size: int, *, medium: bool = False):
        self.size = size
        self.icon_pad = max(1, round(size * .05))
        self.text = ImageFont.load_default(size)
        self.text_stroke = size * .005 if medium else 0

    @cached_property
    def emoji(self) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(ASSETS / "NotoEmoji-Regular.ttf", self.size)

    def runs(self, text):
        for kind, clusters in groupby(GRAPHEMES.findall(text), _run_kind):
            if kind == "crying":
                for cluster in clusters:
                    yield cluster, None
            else:
                yield "".join(clusters), self.emoji if kind == "emoji" else self.text

    def getlength(self, text):
        return sum(self.size + 2 * self.icon_pad if font is None else font.getlength(part)
                   for part, font in self.runs(text))

    def line(self, text, fill):
        left = top = right = bottom = 0
        x = 0.0
        items = []
        for part, font in self.runs(text):
            if font is None:
                icon = _crying_face(self.size)
                y = -round(self.size * .85)
                bounds = (self.icon_pad, y, self.icon_pad + icon.width, y + icon.height)
                items.append((x + self.icon_pad, y, icon, None, 0))
                advance = self.size + 2 * self.icon_pad
            else:
                stroke = self.text_stroke if font is self.text else 0
                bounds = font.getbbox(part, anchor="ls", stroke_width=stroke)
                items.append((x, 0, part, font, stroke))
                advance = font.getlength(part)
            left = min(left, floor(x + bounds[0]))
            right = max(right, ceil(x + max(bounds[2], advance)))
            top = min(top, floor(bounds[1]))
            bottom = max(bottom, ceil(bounds[3]))
            x += advance

        image = Image.new("RGBA", (max(1, right - left), max(1, bottom - top)))
        draw = ImageDraw.Draw(image)
        for x, y, part, font, stroke in items:
            if font is None:
                image.alpha_composite(part, (round(x - left), y - top))
            else:
                draw.text((x - left, -top), part, fill=fill, font=font, anchor="ls", stroke_width=stroke)
        return image

    def block(self, lines, fill, spacing):
        rows = [self.line(line, fill) for line in lines]
        width = max(row.width for row in rows)
        height = sum(row.height for row in rows) + spacing * (len(rows) - 1)
        image = Image.new("RGBA", (width, height))
        y = 0
        for row in rows:
            image.alpha_composite(row, ((width - row.width) // 2, y))
            y += row.height + spacing
        return image
