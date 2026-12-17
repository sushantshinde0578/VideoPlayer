"""Draws assets/icon.ico: a clip with a playhead, in the app's colours."""

from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
image = Image.new("RGBA", (S, S))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((40, 40, S - 40, S - 40), 190, fill="#1E2128")
draw.rounded_rectangle((150, 300, 600, 480), 40, fill="#4F86C2")
draw.rounded_rectangle((430, 560, 874, 740), 40, fill="#3FA58A")
draw.rectangle((492, 230, 532, 830), fill="#FF8A4C")
draw.polygon([(412, 170), (612, 170), (512, 300)], fill="#FF8A4C")
sizes = [(n, n) for n in (16, 24, 32, 48, 64, 128, 256)]
image.resize((256, 256), Image.Resampling.LANCZOS).save(
    Path(__file__).parents[1] / "assets" / "icon.ico", sizes=sizes
)

# Drop-down arrow used by the stylesheet; mid-grey so it suits both themes.
arrow = Image.new("RGBA", (160, 96))
ImageDraw.Draw(arrow).line([(16, 16), (80, 80), (144, 16)], fill="#8A92A0", width=24, joint="curve")
arrow.resize((20, 12), Image.Resampling.LANCZOS).save(
    Path(__file__).parents[1] / "assets" / "theme" / "arrow.png"
)
