"""Draw the SpotDiff icon (the two-bar mark on a graphite tile) as PNG + ICNS."""
import io, os, struct, sys
from PIL import Image, ImageDraw, ImageFilter

S = 2048  # draw at 2x, downsample for clean edges
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
pad = int(S * 100 / 1024)
box = (pad, pad, S - pad, S - pad)
r = int(S * 185 / 1024)
# soft shadow
sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(sh).rounded_rectangle((box[0], box[1] + 24, box[2], box[3] + 24), r, fill=(0, 0, 0, 120))
img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(28)))
d = ImageDraw.Draw(img)
# tile: one neutral, a small tone step from top to bottom
tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
td = ImageDraw.Draw(tile)
for y in range(box[1], box[3]):
    t = (y - box[1]) / (box[3] - box[1])
    c = int(36 - 12 * t)
    td.line([(box[0], y), (box[2], y)], fill=(c, c, c + 2, 255))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle(box, r, fill=255)
img.paste(tile, (0, 0), mask)
d = ImageDraw.Draw(img)
d.rounded_rectangle(box, r, outline=(255, 255, 255, 22), width=4)
# mark: old cut bar (grey) over new cut bar (amber), offset
u = (box[2] - box[0]) / 20.0
def bar(x, y, w, h, fill):
    x0, y0 = box[0] + x * u, box[1] + y * u
    d.rounded_rectangle((x0, y0, x0 + w * u, y0 + h * u), h * u / 2, fill=fill)
bar(3.2, 6.2, 9.6, 2.6, (130, 130, 136, 255))
bar(7.2, 11.2, 9.6, 2.6, (232, 163, 61, 255))
out = img.resize((1024, 1024), Image.LANCZOS)
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
png_path = os.path.join(here, "spotdiff", "assets", "SpotDiff.png")
out.save(png_path)
# ICNS: PNG payloads for 128, 256, 512 and 1024
entries = b""
for typ, size in ((b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic10", 1024)):
    buf = io.BytesIO()
    out.resize((size, size), Image.LANCZOS).save(buf, "PNG")
    data = buf.getvalue()
    entries += typ + struct.pack(">I", len(data) + 8) + data
icns = b"icns" + struct.pack(">I", len(entries) + 8) + entries
open(os.path.join(here, "spotdiff", "assets", "SpotDiff.icns"), "wb").write(icns)
print("icon written")
