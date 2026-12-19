"""Camera in original map pixels, independent of screenshot coordinates."""
from dataclasses import dataclass


@dataclass
class MapViewport:
    width: float = 1000
    height: float = 600
    cx: float = 0
    cy: float = 0
    scale: float = 1

    def fit(self, bounds):
        x0, y0, x1, y1 = bounds
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.scale = .94 * min(self.width / max(1, x1 - x0), self.height / max(1, y1 - y0))

    def to_image(self, x, y):
        return ((x - self.width / 2) / self.scale + self.cx,
                (y - self.height / 2) / self.scale + self.cy)

    def to_screen(self, x, y):
        return ((x - self.cx) * self.scale + self.width / 2,
                (y - self.cy) * self.scale + self.height / 2)

    def zoom(self, factor, x=None, y=None):
        x = self.width / 2 if x is None else x
        y = self.height / 2 if y is None else y
        before = self.to_image(x, y)
        self.scale = min(12., max(.02, self.scale * factor))
        after = self.to_image(x, y)
        self.cx += before[0] - after[0]
        self.cy += before[1] - after[1]

    def pan(self, dx, dy):
        self.cx -= dx / self.scale
        self.cy -= dy / self.scale
