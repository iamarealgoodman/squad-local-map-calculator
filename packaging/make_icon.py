"""Generate the Windows application icon used by the executable and installer."""
from pathlib import Path

from PIL import Image, ImageDraw

PANEL = '#f7f8f1'
BORDER = '#cdd6ca'
ACCENT = '#387a5f'


def main():
    size = 1024
    scale = size / 64
    image = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def point(x, y):
        return round(x * scale), round(y * scale)

    def rect(left, top, right, bottom):
        return point(left, top) + point(right, bottom)

    draw.rounded_rectangle(rect(2, 2, 61, 61), radius=round(14 * scale),
                           fill=PANEL, outline=BORDER, width=round(2 * scale))
    draw.ellipse(rect(15, 15, 49, 49), outline=ACCENT, width=round(3 * scale))
    for start, end in [((32, 8), (32, 20)), ((32, 44), (32, 56)),
                       ((8, 32), (20, 32)), ((44, 32), (56, 32))]:
        draw.line([point(*start), point(*end)], fill=ACCENT, width=round(3 * scale))
    draw.ellipse(rect(28, 28, 36, 36), fill=ACCENT)

    target = Path(__file__).resolve().parent / 'app.ico'
    image.resize((256, 256), Image.Resampling.LANCZOS).save(
        target, format='ICO', sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                     (64, 64), (128, 128), (256, 256)])
    print(target)


if __name__ == '__main__':
    main()
