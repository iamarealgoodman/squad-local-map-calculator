"""A local Windows cursor for active map panning."""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


def _grab_icon():
    # Draw a continuous silhouette at 8x, then antialias at cursor size.
    scale = 8
    hand = Image.new('RGBA', (32 * scale, 32 * scale))
    draw = ImageDraw.Draw(hand)

    def curve(*points):
        # Each quadratic arc shares its endpoint with the next.
        path = [points[0]]
        for i in range(0, len(points)-2, 2):
            a, b, c = points[i:i+3]
            for j in range(1, 13):
                t = j / 12
                path.append(tuple((1-t)**2*x + 2*t*(1-t)*y + t*t*z
                                  for x,y,z in zip(a,b,c)))
        return [(round(x*scale), round(y*scale)) for x,y in path]

    outline = curve(
        (10,16), (9,14), (9,11), (9,7.4), (13.2,8.3),
        (14.9,5.5), (17.7,7.6), (20.6,6.3), (22,9),
        (25.2,8.8), (25.3,12), (26,17.5), (22.8,21.6),
        (22.1,22.6), (22.1,24.4), (17.5,25.3), (13.2,24.6),
        (13,23), (11.3,21.9), (9,20.6), (6,16.4),
        (4.4,14), (6.8,13.6), (8.2,13.5), (10,16))
    ink = '#181b20'
    draw.polygon(outline, fill='white')
    draw.line(outline, fill=ink, width=11, joint='curve')
    for arc in [((13.2,8.3),(12.9,9.3),(13.1,12)),
                ((17.7,7.6),(17.9,9.1),(17.6,11.6)),
                ((22,9),(22.2,10.1),(21.8,12.7))]:
        draw.line(curve(*arc), fill=ink, width=9)

    shadow = Image.new('RGBA', hand.size)
    shadow.putalpha(hand.getchannel('A').filter(ImageFilter.GaussianBlur(6)).point(lambda a: a*.32))
    result = Image.new('RGBA', hand.size)
    result.alpha_composite(shadow, (0, scale))
    result.alpha_composite(hand)
    return result.resize((32,32), Image.Resampling.LANCZOS)


def create_grab_cursor(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'grab.cur'
    data = io.BytesIO()
    _grab_icon().save(data,format='ICO',sizes=[(32,32)],bitmap_format='bmp')
    # CUR uses the ICO container with a type of 2 and a hotspot instead of depth.
    cursor = bytearray(data.getvalue())
    cursor[2:4] = (2).to_bytes(2,'little')
    cursor[10:14] = (16).to_bytes(2,'little') * 2
    path.write_bytes(cursor)
    return '@'+path.resolve().as_posix()
