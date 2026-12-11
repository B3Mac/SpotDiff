"""Build the SpotDiff app icons from art/SpotDiff-logo.png.

Cuts the dark tile out of the flat logo, fits it to the macOS icon grid
(824 px tile on a 1024 canvas, continuous-corner shape, soft shadow) and
writes:
  spotdiff/assets/SpotDiff.png    1024 px, used by the app window
  spotdiff/assets/SpotDiff.icns   used by SpotDiff.app
  ui/src/assets/logo.png          112 px tile for the app header
Pillow only.
"""
import io, math, os, struct
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(HERE, "art", "SpotDiff-logo.png")

S = 2048                      # work at 2x, downsample at the end
TILE = int(S * 824 / 1024)
PAD = (S - TILE) // 2


def squircle(size, n=5.0, steps=2048):
    """Mask for a superellipse |x|^n + |y|^n <= 1 (Apple-style corners)."""
    big = size * 4
    m = Image.new("L", (big, big), 0)
    r = big / 2
    pts = []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        c, s = math.cos(t), math.sin(t)
        pts.append((r + r * math.copysign(abs(c) ** (2 / n), c),
                    r + r * math.copysign(abs(s) ** (2 / n), s)))
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m.resize((size, size), Image.LANCZOS)


def tile_from_logo(path):
    """Square crop of the logo's tile, inset a couple of px from its edge."""
    src = Image.open(path).convert("RGB")
    lit = src.convert("L").point(lambda v: 255 if v > 4 else 0)
    l, t, r, b = lit.getbbox()
    side = min(r - l, b - t) - 4
    cx, cy = (l + r) / 2, (t + b) / 2
    box = (round(cx - side / 2), round(cy - side / 2))
    return src.crop((box[0], box[1], box[0] + side, box[1] + side))


def main():
    tile = tile_from_logo(SRC).resize((TILE, TILE), Image.LANCZOS).convert("RGBA")
    mask = squircle(TILE)

    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 120), (PAD, PAD + 24), mask)
    canvas = Image.alpha_composite(canvas, shadow.filter(ImageFilter.GaussianBlur(28)))
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(tile, (PAD, PAD), mask)
    canvas = Image.alpha_composite(canvas, layer)

    out = canvas.resize((1024, 1024), Image.LANCZOS)
    assets = os.path.join(HERE, "spotdiff", "assets")
    out.save(os.path.join(assets, "SpotDiff.png"), optimize=True)

    entries = b""
    for typ, size in ((b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic10", 1024)):
        buf = io.BytesIO()
        out.resize((size, size), Image.LANCZOS).save(buf, "PNG", optimize=True)
        data = buf.getvalue()
        entries += typ + struct.pack(">I", len(data) + 8) + data
    with open(os.path.join(assets, "SpotDiff.icns"), "wb") as f:
        f.write(b"icns" + struct.pack(">I", len(entries) + 8) + entries)

    # header mark: just the tile, no shadow or margin
    head = Image.new("RGBA", (TILE, TILE), (0, 0, 0, 0))
    head.paste(tile, (0, 0), mask)
    ui_assets = os.path.join(HERE, "ui", "src", "assets")
    os.makedirs(ui_assets, exist_ok=True)
    head.resize((112, 112), Image.LANCZOS).save(os.path.join(ui_assets, "logo.png"), optimize=True)
    print("icons written")


if __name__ == "__main__":
    main()
