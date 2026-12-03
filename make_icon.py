# -*- coding: utf-8 -*-
"""
生成晚报图标（同款不同色：复刻 homjanon/inv 的「圆角方块 + 白色折线图 + 半透明面积」）
纯标准库实现 PNG 编码，不依赖 Pillow。

配色换成晚间色系：深靛蓝底 + 青绿折线，呼应"20:00 收盘复盘"。
输出 512 / 192 / maskable-512 / apple-touch-180。
"""
import math
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "docs", "icons")

# ── 配色（同款不同色）──
BG_TOP = (30, 58, 138)      # #1E3A8A 深靛
BG_BOTTOM = (15, 32, 84)    # #0F2054 更深，做出极淡纵向渐变
LINE = (255, 255, 255)      # 折线保持白色（与 inv 同款）
AREA = (96, 165, 250)       # #60A5FA 比底色略亮的蓝，低透明度面积填充
DOT = (255, 255, 255)
AREA_ALPHA = 0.30
SOFT = 8.0


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def blend(dst, src, alpha):
    return tuple(int(round(dst[i] + (src[i] - dst[i]) * alpha)) for i in range(3))


def make_icon(size, maskable=False):
    """返回 RGB 像素数组（逐行），已做圆角/安全区"""
    px = bytearray(size * size * 3)
    # 圆角半径：普通版 22.5%（iOS 图标观感）；maskable 版用满幅背景（系统自行裁切）
    radius = 0 if maskable else size * 0.225
    pad = size * 0.185 if maskable else size * 0.17   # 图形内边距

    # 折线关键点（与 inv 同款：起伏 → 急拉，末端一个圆点）
    # 归一化到图形区域内
    def P(x, y):
        return (pad + x * (size - 2 * pad), pad + y * (size - 2 * pad))

    pts = [P(0.00, 0.74), P(0.28, 0.52), P(0.47, 0.68), P(1.00, 0.14)]
    stroke = max(2.0, size * 0.062)     # 线宽
    dot_r = size * 0.038

    # 面积填充的底边：与 inv 一致，落在最低点下方一小段，不触卡片边缘
    base_y = _poly_y(pts, pts[0][0]) + (size - 2 * pad) * 0.22

    for y in range(size):
        for x in range(size):
            cx, cy = x + 0.5, y + 0.5

            # 圆角判定（普通版）
            inside = True
            if radius > 0:
                r = radius
                for ox, oy in ((r, r), (size - r, r), (r, size - r), (size - r, size - r)):
                    pass
                if cx < r and cy < r:
                    inside = math.hypot(cx - r, cy - r) <= r
                elif cx > size - r and cy < r:
                    inside = math.hypot(cx - (size - r), cy - r) <= r
                elif cx < r and cy > size - r:
                    inside = math.hypot(cx - r, cy - (size - r)) <= r
                elif cx > size - r and cy > size - r:
                    inside = math.hypot(cx - (size - r), cy - (size - r)) <= r

            if not inside:
                c = (0, 0, 0)
            else:
                # 背景纵向渐变
                c = lerp(BG_TOP, BG_BOTTOM, min(1.0, max(0.0, (cy - pad * 0.2) / size)))

                # ① 面积填充：由「折线 + 底边」围成的多边形，向内做一点柔化
                #    用 point-in-polygon 判定，形状天然随折线走，不会出现矩形硬边
                if inside and cy <= base_y and _in_area(pts, base_y, cx, cy):
                    d_edge = _dist_to_area_edge(pts, base_y, cx, cy)
                    # 距底边的深度决定透明度：贴折线最浓，接近底边归零，
                    # 这样底边没有硬线（inv 的观感），而折线边缘保持干净
                    depth = (cy - _poly_y(pts, cx)) / max(1.0, base_y - _poly_y(pts, cx))
                    a = AREA_ALPHA * max(0.0, 1.0 - depth) ** 1.5
                    a *= min(1.0, d_edge / SOFT)
                    if a > 0.006:
                        c = blend(c, AREA, a)

                # ② 白色折线（带一点抗锯齿）
                d = _dist_to_poly(pts, cx, cy)
                if d <= stroke / 2 + 1:
                    a = 1.0 if d <= stroke / 2 - 0.5 else max(0.0, 0.5 - (d - stroke / 2 + 0.5) * 0.5)
                    c = blend(c, LINE, min(1.0, a))

                # ③ 末端圆点
                ex, ey = pts[-1]
                dd = math.hypot(cx - ex, cy - ey)
                if dd <= dot_r + 1:
                    a = 1.0 if dd <= dot_r - 0.5 else max(0.0, 0.5 - (dd - dot_r + 0.5) * 0.5)
                    c = blend(c, DOT, min(1.0, a))

            i = (y * size + x) * 3
            px[i:i + 3] = bytes(c)
    return px


def _poly_y(pts, x):
    """折线在 x 处的 y（分段线性）"""
    if x <= pts[0][0]:
        return pts[0][1]
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        if x0 <= x <= x1:
            t = (x - x0) / (x1 - x0) if x1 > x0 else 0
            return y0 + (y1 - y0) * t
    return pts[-1][1]


def _area_poly(pts, base_y):
    """面积多边形：折线 + 底部两个内收点（避免矩形硬边）"""
    inset = (pts[-1][0] - pts[0][0]) * 0.10
    return list(pts) + [(pts[-1][0] - inset, base_y), (pts[0][0] + inset, base_y)]


def _in_area(pts, base_y, px, py):
    """点是否落在「折线下方面积」多边形内（奇偶规则）"""
    poly = _area_poly(pts, base_y)
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > py) != (y1 > py):
            xint = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if px < xint:
                inside = not inside
    return inside


def _dist_to_area_edge(pts, base_y, px, py):
    """到面积多边形边缘的最小距离（用于边缘柔化）"""
    poly = _area_poly(pts, base_y)
    n = len(poly)
    best = 1e18
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / L2))
        best = min(best, math.hypot(px - (x0 + t * dx), py - (y0 + t * dy)))
    return best


def _dist_to_poly(pts, px, py):
    """点到折线的最小距离"""
    best = 1e18
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / L2))
        qx, qy = x0 + t * dx, y0 + t * dy
        d = math.hypot(px - qx, py - qy)
        if d < best:
            best = d
    return best


def write_png(path, size, px):
    raw = bytearray()
    stride = size * 3
    for y in range(size):
        raw.append(0)                      # filter: none
        raw += px[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    open(path, "wb").write(png)
    print(f"  {os.path.basename(path)}  {size}x{size}  {len(png):,} B")


def main():
    os.makedirs(OUT, exist_ok=True)
    write_png(os.path.join(OUT, "icon-512.png"), 512, make_icon(512))
    write_png(os.path.join(OUT, "icon-192.png"), 192, make_icon(192))
    write_png(os.path.join(OUT, "icon-maskable-512.png"), 512, make_icon(512, maskable=True))
    write_png(os.path.join(OUT, "apple-touch-icon.png"), 180, make_icon(180))


if __name__ == "__main__":
    main()
