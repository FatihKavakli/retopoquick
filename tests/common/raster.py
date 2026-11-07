"""Tiny RGB rasterizer for test drawings (polygons, lines, dots) written as PNG (no dependencies)."""

import struct
import zlib


class Canvas:
    def __init__(self, w, h, bg=(29, 31, 36)):
        self.w, self.h = w, h
        self.px = bytearray(bg * (w * h))

    def _blend(self, x, y, c, a):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            for k in range(3):
                self.px[i + k] = int(self.px[i + k] * (1 - a) + c[k] * a)

    def polygon(self, pts, color, alpha=1.0):
        if len(pts) < 3: return
        ys = [p[1] for p in pts]
        y0, y1 = max(0, int(min(ys))), min(self.h - 1, int(max(ys)) + 1)
        n = len(pts)
        for y in range(y0, y1 + 1):
            yc = y + 0.5
            xs = []
            for k in range(n):
                (ax, ay), (bx, by) = pts[k], pts[(k + 1) % n]
                if (ay > yc) != (by > yc):
                    xs.append(ax + (yc - ay) * (bx - ax) / (by - ay))
            xs.sort()
            for a, b in zip(xs[0::2], xs[1::2]):
                for x in range(max(0, int(a + 0.5)), min(self.w, int(b + 0.5))):
                    self._blend(x, y, color, alpha)

    def line(self, a, b, color, width=1):
        (x0, y0), (x1, y1) = a, b
        steps = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
        r = max(0, width // 2)
        for s in range(steps + 1):
            t = s / steps
            x, y = int(x0 + (x1 - x0) * t), int(y0 + (y1 - y0) * t)
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    self._blend(x + dx, y + dy, color, 1.0)

    def dot(self, p, color, r=4):
        cx, cy = int(p[0]), int(p[1])
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if dx * dx + dy * dy <= r * r: self._blend(cx + dx, cy + dy, color, 1.0)

    def png(self, path):
        raw = b''.join(b'\x00' + bytes(self.px[y * self.w * 3:(y + 1) * self.w * 3]) for y in range(self.h))
        def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
        data = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', self.w, self.h, 8, 2, 0, 0, 0))
                + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))
        with open(path, 'wb') as f: f.write(data)
