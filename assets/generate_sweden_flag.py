# assets/generate_sweden_flag.py
# -------------------------------
# One-off helper script that draws a simple Swedish flag icon and saves it as
# a PNG file (sweden_flag.png, next to this script).
#
# WHY do we need this instead of just typing the 🇸🇪 emoji in the code?
# Flag emoji characters only look like a flag if the viewer's operating
# system/browser font decides to draw them that way. macOS, iOS, and Android
# usually do — but Windows deliberately does NOT render country flag emoji as
# flags (it shows two letters, e.g. "SE", instead), so the 🇸🇪 emoji looks
# broken for many Windows users. A real image file doesn't have this problem:
# every browser just displays the picture, the same way everywhere.
#
# You normally don't need to run this script — the generated sweden_flag.png
# is already committed to the repo. Only re-run it if you want to tweak the
# flag's size or colors.
#
#   python assets/generate_sweden_flag.py
#
from pathlib import Path
from PIL import Image, ImageDraw

# Official Swedish flag proportions (per the Swedish Flag Act): the flag is
# built on a 16 (width) x 10 (height) unit grid, with a 2-unit-wide yellow
# "Scandinavian cross" whose vertical bar sits 5 units from the hoist (left)
# edge rather than in the exact center.
UNIT = 20  # pixels per grid unit - raise this for a higher-resolution image.
WIDTH = 16 * UNIT
HEIGHT = 10 * UNIT

BLUE = (0, 106, 167)    # Official Swedish flag blue.
YELLOW = (254, 204, 0)  # Official Swedish flag yellow.

img = Image.new("RGB", (WIDTH, HEIGHT), BLUE)
draw = ImageDraw.Draw(img)

# Horizontal bar of the cross (2 units tall, centered top-to-bottom).
draw.rectangle([0, 4 * UNIT, WIDTH, 6 * UNIT], fill=YELLOW)
# Vertical bar of the cross (2 units wide, offset toward the hoist/left side).
draw.rectangle([5 * UNIT, 0, 7 * UNIT, HEIGHT], fill=YELLOW)

out_path = Path(__file__).parent / "sweden_flag.png"
img.save(out_path)
print(f"Saved {out_path} ({WIDTH}x{HEIGHT}px)")
