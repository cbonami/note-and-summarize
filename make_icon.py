"""Draw the desktop-shortcut icon: a microphone with a red record dot.

Usage (needs Pillow: pip install pillow):
    python make_icon.py                         # writes meeting_notes.ico next to this script
    python make_icon.py --preview preview.png   # also writes a 256 px PNG preview

The shortcut points at meeting_notes.ico, so after regenerating it Windows may
need a log-off or Explorer restart to refresh its icon cache.
"""
import argparse
from pathlib import Path

from PIL import Image, ImageDraw

ap = argparse.ArgumentParser(description="Generate the Meeting Notes shortcut icon.")
ap.add_argument("--out", type=Path, default=Path(__file__).with_name("meeting_notes.ico"))
ap.add_argument("--preview", type=Path, help="optional PNG preview path")
args = ap.parse_args()

S = 1024  # draw large, downsample for smooth edges
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

# Background: rounded square with a vertical indigo -> teal gradient
grad = Image.new("RGBA", (S, S))
top, bottom = (79, 70, 229), (13, 148, 136)
gd = ImageDraw.Draw(grad)
for y in range(S):
    t = y / (S - 1)
    gd.line([(0, y), (S, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([32, 32, S - 32, S - 32], radius=220, fill=255)
img.paste(grad, (0, 0), mask)

d = ImageDraw.Draw(img)
white = (255, 255, 255, 255)
cx = S // 2 - 40

# Mic capsule
d.rounded_rectangle([cx - 130, 190, cx + 130, 600], radius=130, fill=white)
# Grille lines on the capsule
for y in (330, 400, 470):
    d.line([(cx - 70, y), (cx + 70, y)], fill=(79, 70, 229, 140), width=22)
# U-shaped holder
w = 44
d.arc([cx - 210, 330, cx + 210, 730], start=0, end=180, fill=white, width=w)
d.line([(cx - 210 + w // 2, 530), (cx - 210 + w // 2, 535)], fill=white, width=w)
d.rectangle([cx - 210, 500, cx - 210 + w, 532], fill=white)
d.rectangle([cx + 210 - w, 500, cx + 210, 532], fill=white)
# Stem and base
d.rectangle([cx - 22, 728, cx + 22, 830], fill=white)
d.rounded_rectangle([cx - 130, 815, cx + 130, 860], radius=22, fill=white)

# Red "recording" dot with white ring, top right
rx, ry, r = 790, 250, 120
d.ellipse([rx - r - 26, ry - r - 26, rx + r + 26, ry + r + 26], fill=white)
d.ellipse([rx - r, ry - r, rx + r, ry + r], fill=(239, 68, 68, 255))

final = img.resize((256, 256), Image.LANCZOS)
if args.preview:
    final.save(args.preview)
final.save(args.out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
