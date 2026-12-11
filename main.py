#!/usr/bin/env python3
"""One Image: The Fridge at 3 A.M.

A midnight poker game inside a fridge, drawn with a tiny pure-stdlib
rasterizer.  Rendered at 2048x2048 and box-downsampled to 1024x1024
for antialiasing, then encoded as PNG with zlib + struct.
Fully deterministic: no randomness, no timestamps.
"""
import math
import os
import struct
import sys
import zlib

SS = 2                      # supersampling factor
W = H = 1024 * SS           # internal framebuffer size
fb = bytearray(W * H * 3)   # RGB framebuffer


# ---------------------------------------------------------------- rasterizer
def _span(y, x0, x1, color, alpha=255):
    """Fill one horizontal span (internal pixel coords), clipped."""
    if y < 0 or y >= H or x1 < 0 or x0 >= W:
        return
    if x0 < 0:
        x0 = 0
    if x1 >= W:
        x1 = W - 1
    if x1 < x0:
        return
    base = (y * W + x0) * 3
    n = x1 - x0 + 1
    if alpha >= 255:
        fb[base:base + n * 3] = bytes(color) * n
    elif alpha > 0:
        ia = 255 - alpha
        r, g, b = color
        for i in range(base, base + n * 3, 3):
            fb[i] = (r * alpha + fb[i] * ia) // 255
            fb[i + 1] = (g * alpha + fb[i + 1] * ia) // 255
            fb[i + 2] = (b * alpha + fb[i + 2] * ia) // 255


def rect(x, y, w, h, color, alpha=255):
    x0, y0 = int(x * SS), int(y * SS)
    x1, y1 = int((x + w) * SS) - 1, int((y + h) * SS) - 1
    for yy in range(y0, y1 + 1):
        _span(yy, x0, x1, color, alpha)


def rrect(x, y, w, h, rad, color, alpha=255):
    x0, y0 = x * SS, y * SS
    x1, y1 = (x + w) * SS - 1, (y + h) * SS - 1
    r = rad * SS
    for yy in range(int(y0), int(y1) + 1):
        dy = 0.0
        if yy < y0 + r:
            dy = y0 + r - yy
        elif yy > y1 - r:
            dy = yy - (y1 - r)
        inset = 0 if dy == 0 else r - math.sqrt(max(0.0, r * r - dy * dy))
        _span(yy, int(x0 + inset), int(x1 - inset), color, alpha)


def ellipse(cx, cy, rx, ry, color, alpha=255):
    cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
    for yy in range(int(cy - ry), int(cy + ry) + 1):
        t = (yy - cy) / ry
        if abs(t) > 1:
            continue
        dx = rx * math.sqrt(1 - t * t)
        _span(yy, int(cx - dx), int(cx + dx), color, alpha)


def circle(cx, cy, r, color, alpha=255):
    ellipse(cx, cy, r, r, color, alpha)


def polygon(points, color, alpha=255):
    pts = [(x * SS, y * SS) for x, y in points]
    ys = [p[1] for p in pts]
    n = len(pts)
    for yy in range(int(min(ys)), int(max(ys)) + 1):
        nodes = []
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            if (y1 <= yy < y2) or (y2 <= yy < y1):
                nodes.append(x1 + (yy - y1) * (x2 - x1) / (y2 - y1))
        nodes.sort()
        for i in range(0, len(nodes) - 1, 2):
            _span(yy, int(nodes[i]), int(nodes[i + 1]), color, alpha)


def line(x1, y1, x2, y2, width, color, alpha=255):
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length * width / 2, dx / length * width / 2
    polygon([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
             (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)], color, alpha)
    circle(x1, y1, width / 2, color, alpha)
    circle(x2, y2, width / 2, color, alpha)


def arc(cx, cy, rx, ry, a0, a1, width, color, alpha=255):
    """Arc in degrees; 0 = east, positive angles go clockwise (screen)."""
    steps = max(8, int(abs(a1 - a0) / 6))
    prev = None
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        p = (cx + rx * math.cos(a), cy + ry * math.sin(a))
        if prev:
            line(prev[0], prev[1], p[0], p[1], width, color, alpha)
        prev = p


def glow(cx, cy, rx, ry, color, max_alpha):
    """Soft elliptical radial glow, alpha quantized for PNG size."""
    x0, x1 = int((cx - rx) * SS), int((cx + rx) * SS)
    y0, y1 = int((cy - ry) * SS), int((cy + ry) * SS)
    r, g, b = color
    for yy in range(max(0, y0), min(H, y1)):
        ty = ((yy / SS) - cy) / ry
        base = yy * W * 3
        for xx in range(max(0, x0), min(W, x1)):
            tx = ((xx / SS) - cx) / rx
            d2 = tx * tx + ty * ty
            if d2 >= 1:
                continue
            a = int(max_alpha * (1 - d2) ** 1.6) // 3 * 3
            if a <= 0:
                continue
            ia = 255 - a
            i = base + xx * 3
            fb[i] = (r * a + fb[i] * ia) // 255
            fb[i + 1] = (g * a + fb[i + 1] * ia) // 255
            fb[i + 2] = (b * a + fb[i + 2] * ia) // 255


def vgradient(x, y, w, h, top, bottom, steps=48):
    for i in range(steps):
        t = i / (steps - 1)
        c = tuple(int(top[k] + (bottom[k] - top[k]) * t) for k in range(3))
        rect(x, y + h * i / steps, w, h / steps + 1, c)


def mix(c1, c2, t):
    return tuple(int(c1[k] + (c2[k] - c1[k]) * t) for k in range(3))


def shade(color, f):
    return tuple(max(0, min(255, int(v * f))) for v in color)


# ------------------------------------------------------------------- palette
INK = (24, 26, 38)          # near-black outline / pupils
WALL_TOP = (16, 52, 74)
WALL_BOT = (7, 30, 46)
WALL_SIDE = (5, 22, 36)
SHELF = (146, 196, 214)
SHELF_EDGE = (96, 150, 172)
WARM = (255, 205, 110)
CREAM = (255, 246, 224)
WHITE = (252, 252, 250)
CHEESE = (255, 190, 44)
CHEESE_D = (232, 148, 24)
PICKLE = (96, 176, 72)
PICKLE_D = (58, 128, 52)
GLASS = (170, 220, 232)
EGG = (255, 250, 238)
VISOR = (34, 158, 92)
KETCH = (216, 44, 40)
KETCH_D = (168, 26, 30)
FELT = (24, 122, 84)
FELT_D = (16, 94, 64)
PINK = (255, 168, 196)
BROWN = (122, 72, 44)
BLUE = (52, 110, 210)
RED = (220, 52, 52)
GOLD = (255, 204, 64)


# --------------------------------------------------------------- small props
def outline_ellipse(cx, cy, rx, ry, width, color):
    arc(cx, cy, rx, ry, 0, 360, width, color)


def eye(cx, cy, r, look_x=0, look_y=0, lid=0.0):
    circle(cx, cy, r, WHITE)
    circle(cx + look_x, cy + look_y, r * 0.52, INK)
    circle(cx + look_x - r * 0.18, cy + look_y - r * 0.2, r * 0.16, WHITE)
    if lid > 0:  # heavy eyelid across the top of the eye
        ellipse(cx, cy - r * (1.05 - lid), r * 1.02, r * 0.75, INK)


def closed_eye(cx, cy, r, color=INK):
    arc(cx, cy - r * 0.4, r, r * 0.8, 25, 155, 6, color)


def smile(cx, cy, r, width=7, color=INK):
    arc(cx, cy - r * 0.35, r, r * 0.85, 30, 150, width, color)


def smirk(cx, cy, r, color=INK):
    arc(cx - r * 0.3, cy - r * 0.5, r, r * 0.8, 45, 125, 7, color)


def card(cx, cy, angle_deg, pip, w=44, h=62):
    """A tiny playing card, rotated, white with a bold pip."""
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    corners = []
    for dx, dy in ((-w / 2, -h / 2), (w / 2, -h / 2),
                   (w / 2, h / 2), (-w / 2, h / 2)):
        corners.append((cx + dx * ca - dy * sa, cy + dx * sa + dy * ca))
    # soft shadow, then card body, then a pip in the middle
    polygon([(x + 4, y + 5) for x, y in corners], INK, 90)
    polygon(corners, WHITE)
    for i in range(4):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % 4]
        line(x1, y1, x2, y2, 3, (170, 180, 196))
    circle(cx, cy, 9, pip)
    circle(cx - w * 0.28 * ca, cy - w * 0.28 * sa - 16, 4.5, pip)


def card_fan(cx, cy, base_angle, pips=(RED, INK)):
    card(cx - 16, cy + 4, base_angle - 16, pips[0])
    card(cx + 16, cy + 4, base_angle + 16, pips[1])


def chip_stack(cx, cy, color, count=4, r=21):
    for i in range(count):
        y = cy - i * 8
        ellipse(cx, y, r, r * 0.38, shade(color, 0.72))
        ellipse(cx, y - 4, r, r * 0.38, color)
        ellipse(cx, y - 4, r * 0.55, r * 0.2, WHITE, 200)


def chip_pile(cx, cy):
    spots = [(-54, 8, RED), (-18, -4, GOLD), (20, 6, BLUE), (56, -2, PICKLE),
             (-36, -16, BLUE), (2, -18, RED), (38, -16, GOLD), (0, -30, GOLD)]
    for dx, dy, c in spots:
        ellipse(cx + dx, cy + dy, 26, 11, shade(c, 0.7))
        ellipse(cx + dx, cy + dy - 5, 26, 11, c)
        ellipse(cx + dx, cy + dy - 5, 13, 5.5, WHITE, 210)


def sweat_drop(cx, cy, s=1.0):
    polygon([(cx, cy - 16 * s), (cx - 9 * s, cy + 6 * s),
             (cx + 9 * s, cy + 6 * s)], (140, 210, 250))
    circle(cx, cy + 6 * s, 9 * s, (140, 210, 250))
    circle(cx - 3 * s, cy + 3 * s, 3 * s, WHITE)


def zzz(cx, cy, s=1.0, color=(190, 224, 245)):
    """A little 'Z' drawn from three strokes."""
    w, h = 26 * s, 30 * s
    line(cx - w / 2, cy - h / 2, cx + w / 2, cy - h / 2, 8 * s, color)
    line(cx + w / 2, cy - h / 2, cx - w / 2, cy + h / 2, 8 * s, color)
    line(cx - w / 2, cy + h / 2, cx + w / 2, cy + h / 2, 8 * s, color)


def shadow(cx, cy, rx, ry, alpha=110):
    ellipse(cx, cy, rx, ry, (2, 12, 22), alpha)


# ---------------------------------------------------------------- background
def draw_fridge():
    vgradient(0, 0, 1024, 1024, WALL_TOP, WALL_BOT)
    # side walls in perspective, darker than the back wall
    polygon([(0, 0), (74, 60), (74, 964), (0, 1024)], WALL_SIDE)
    polygon([(1024, 0), (950, 60), (950, 964), (1024, 1024)], WALL_SIDE)
    polygon([(0, 0), (1024, 0), (950, 60), (74, 60)], shade(WALL_SIDE, 1.5))
    # faint frost speckles on the back wall (fixed pseudo-random pattern)
    for i in range(90):
        x = 100 + (i * 173) % 830
        y = 80 + (i * 291) % 860
        circle(x, y, 2.2, (150, 200, 220), 60)
    # door bins hinted on the left wall
    for y in (300, 560):
        polygon([(6, y), (66, y + 26), (66, y + 96), (6, y + 78)],
                (20, 58, 82), 160)


def shelf(y, front_h=22):
    """A glass shelf: lit top surface + front edge."""
    polygon([(74, y), (950, y), (986, y + 34), (38, y + 34)],
            mix(SHELF, WARM, 0.18))
    rect(38, y + 34, 948, front_h, SHELF_EDGE)
    rect(38, y + 34, 948, 5, mix(SHELF, WHITE, 0.5))


def dim_jar(cx, base_y, w, h, body, lid):
    rrect(cx - w / 2, base_y - h, w, h, 12, body)
    rrect(cx - w / 2 - 4, base_y - h - 16, w + 8, 20, 6, lid)
    rect(cx - w / 2 + 8, base_y - h + 14, 10, h - 34, WHITE, 70)


def dim_bottle(cx, base_y, w, h, body):
    rrect(cx - w / 2, base_y - h * 0.72, w, h * 0.72, 14, body)
    polygon([(cx - w / 2, base_y - h * 0.72), (cx - w * 0.18, base_y - h),
             (cx + w * 0.18, base_y - h), (cx + w / 2, base_y - h * 0.72)],
            body)
    rect(cx - w * 0.18, base_y - h - 14, w * 0.36, 16, shade(body, 0.7))
    rect(cx - w / 2 + 7, base_y - h * 0.6, 9, h * 0.42, WHITE, 60)


def draw_top_shelf():
    # sleepy background groceries, dimmed so the game stays the focus
    dim_bottle(150, 252, 62, 150, (38, 92, 96))
    dim_jar(248, 252, 78, 104, (110, 66, 84), (70, 44, 58))
    dim_jar(330, 252, 60, 80, (66, 104, 70), (44, 72, 50))
    dim_bottle(716, 252, 56, 132, (96, 70, 44))
    dim_jar(806, 252, 84, 112, (74, 88, 122), (50, 60, 88))
    # a sleepy yogurt cup, eyes shut
    polygon([(862, 190), (934, 190), (922, 252), (874, 252)], (150, 120, 160))
    rect(856, 178, 84, 16, (190, 160, 200))
    closed_eye(886, 222, 9, (60, 40, 76))
    closed_eye(912, 222, 9, (60, 40, 76))
    shelf(252)


def draw_clock():
    # small wall clock on the back wall: both hands up, 3 a.m.
    cx, cy, r = 512, 148, 62
    circle(cx + 5, cy + 7, r, INK, 110)
    circle(cx, cy, r, (226, 238, 244))
    circle(cx, cy, r - 9, CREAM)
    for k in range(12):
        a = math.radians(k * 30)
        x1, y1 = cx + (r - 18) * math.sin(a), cy - (r - 18) * math.cos(a)
        x2, y2 = cx + (r - 12) * math.sin(a), cy - (r - 12) * math.cos(a)
        line(x1, y1, x2, y2, 4, INK)
    line(cx, cy, cx, cy - 38, 8, INK)          # minute hand straight up
    line(cx, cy, cx + 30, cy, 9, RED)          # hour hand on the 3
    circle(cx, cy, 7, INK)


def draw_bulb():
    # the fridge bulb, top-right corner, source of the warm pool
    glow(884, 104, 330, 280, WARM, 120)
    rect(862, 44, 44, 26, (90, 100, 116))       # socket
    circle(884, 104, 40, (255, 226, 150))
    circle(884, 104, 40, WARM, 90)
    circle(870, 90, 13, WHITE, 230)
    arc(884, 104, 40, 40, 0, 360, 5, (214, 160, 70))


# ---------------------------------------------------------------- characters
def draw_egg():
    # empty carton beside the dealer, lid flopped open behind
    polygon([(322, 500), (428, 500), (442, 442), (336, 442)], (168, 150, 128))
    polygon([(314, 500), (436, 500), (424, 566), (326, 566)], (196, 176, 150))
    for i in range(3):
        ellipse(348 + i * 38, 502, 17, 9, (150, 132, 110))
    ellipse(348, 494, 14, 17, shade(EGG, 0.92))     # eggs still in the carton
    ellipse(386, 494, 14, 17, shade(EGG, 0.92))
    rect(314, 528, 122, 10, (170, 152, 128))
    # the egg himself, back-center, dealing
    shadow(502, 566, 104, 20, 90)
    ellipse(502, 438, 104, 128, shade(EGG, 0.88))
    ellipse(496, 432, 100, 124, EGG)
    ellipse(470, 330, 16, 20, WHITE, 170)          # shell highlight
    # open-top dealer's visor: the egg crown pokes out ABOVE a curved
    # green strap across the forehead, translucent brim jutting forward
    polygon([(428, 348), (462, 338), (502, 336), (542, 338), (576, 348),
             (588, 380), (546, 390), (502, 392), (458, 390), (416, 380)],
            shade(VISOR, 0.82))                    # forehead strap
    polygon([(428, 348), (462, 338), (502, 336), (542, 338), (576, 348),
             (580, 362), (502, 352), (424, 362)], VISOR)
    ellipse(502, 394, 132, 21, shade(VISOR, 0.72))  # brim underside/shadow
    ellipse(502, 388, 132, 20, (72, 204, 128), 218)  # translucent brim
    arc(502, 388, 132, 20, 15, 165, 5, (170, 245, 200), 220)  # brim edge
    line(438, 382, 470, 394, 7, WHITE, 110)         # plastic sheen streaks
    line(528, 380, 562, 392, 7, WHITE, 90)
    # face: calm dealer eyes glancing at the cheese, small knowing smile
    eye(462, 450, 19, look_x=-6, look_y=3)
    eye(542, 450, 19, look_x=-6, look_y=3)
    arc(462, 420, 20, 12, 200, 320, 6, INK)        # brows
    arc(542, 420, 20, 12, 220, 340, 6, INK)
    smile(502, 492, 26)
    circle(428, 486, 15, PINK, 130)
    circle(576, 486, 15, PINK, 130)
    # little red bow tie under the chin
    polygon([(502, 540), (466, 524), (466, 556)], RED)
    polygon([(502, 540), (538, 524), (538, 556)], RED)
    circle(502, 540, 9, shade(RED, 0.75))


def draw_cheese():
    # big wedge on the left, tip pointing at the table, unreadable
    shadow(205, 716, 130, 22, 90)
    polygon([(104, 700), (356, 612), (356, 656), (104, 744)],
             CHEESE_D)                              # underside facet
    polygon([(104, 462), (356, 612), (104, 700)], CHEESE)
    circle(104, 462, 26, CHEESE)
    circle(104, 700, 26, CHEESE)
    polygon([(80, 462), (106, 462), (106, 700), (80, 700)],
             (240, 120, 32))                        # rind
    # holes
    for cx, cy, r in ((150, 648, 21), (248, 596, 15), (292, 622, 11),
                      (196, 560, 12)):
        circle(cx, cy, r, CHEESE_D)
        arc(cx, cy, r, r, 20, 160, 5, shade(CHEESE_D, 0.8))
    # dark sunglasses, the whole personality
    line(252, 522, 322, 556, 10, INK)               # strap to the tip
    rrect(100, 494, 158, 58, 24, INK)
    rrect(108, 501, 64, 44, 18, (44, 52, 78))
    rrect(184, 501, 64, 44, 18, (44, 52, 78))
    line(118, 538, 146, 508, 9, WHITE, 190)         # lens glints
    line(194, 538, 222, 508, 9, WHITE, 190)
    smirk(182, 612, 38)                             # cool little smirk
    circle(122, 592, 13, (255, 150, 90), 150)       # cheek


def draw_pickle():
    cx = 812
    shadow(cx, 792, 104, 20, 100)
    # brine + the spears still in the jar
    rrect(cx - 88, 486, 176, 300, 26, (120, 170, 120), 120)
    for dx, tilt in ((-52, -8), (0, 4), (52, 10)):
        line(cx + dx, 770, cx + dx + tilt, 560, 44, shade(PICKLE, 0.78))
    # the hero pickle, leaning right out of the jar toward the table
    line(806, 580, 884, 348, 96, shade(PICKLE_D, 0.9))
    line(800, 574, 876, 344, 88, PICKLE)
    for t in (0.18, 0.38, 0.58, 0.78):              # bumps
        bx = 800 + (876 - 800) * t
        by = 574 + (344 - 574) * t
        circle(bx - 26, by + 6, 8, shade(PICKLE, 1.18))
        circle(bx + 24, by - 10, 7, shade(PICKLE, 1.18))
    # face near the top, eyes locked on the pot, big grin
    eye(848, 392, 16, look_x=-7, look_y=5)
    eye(902, 378, 16, look_x=-7, look_y=5)
    arc(848, 366, 19, 11, 195, 330, 6, INK)
    arc(902, 352, 19, 11, 210, 345, 6, INK)
    ellipse(872, 432, 27, 19, (70, 34, 30))         # open grin
    ellipse(872, 424, 24, 11, WHITE)                # teeth
    circle(822, 428, 13, (255, 150, 110), 140)
    # jar glass over the bottom half
    rrect(cx - 92, 478, 184, 308, 28, GLASS, 66)
    arc(cx, 506, 92, 30, 0, 360, 7, (200, 232, 242), 200)   # jar mouth rim
    line(cx - 92, 506, cx - 92, 756, 7, (200, 232, 242), 170)
    line(cx + 92, 506, cx + 92, 756, 7, (200, 232, 242), 170)
    arc(cx, 758, 92, 28, 0, 180, 7, (200, 232, 242), 170)
    rect(cx - 72, 540, 16, 190, WHITE, 80)          # glass highlight
    # lid tossed on the shelf beside the jar
    ellipse(688, 786, 44, 15, shade(GOLD, 0.75))
    ellipse(688, 780, 44, 15, GOLD)
    ellipse(688, 780, 30, 9, shade(GOLD, 1.12))


def draw_ketchup():
    # front and center-left, foreground, sweating over a bad hand
    cx = 392
    shadow(cx, 928, 92, 20, 120)
    rrect(cx - 78, 686, 156, 240, 36, KETCH_D)      # body
    rrect(cx - 78, 678, 156, 240, 36, KETCH)
    polygon([(cx - 78, 706), (cx - 30, 630), (cx + 30, 630), (cx + 78, 706)],
            KETCH)                                   # shoulders
    rect(cx - 30, 598, 60, 40, KETCH)                # neck
    rrect(cx - 38, 562, 76, 42, 10, CREAM)           # cap
    for i in range(5):
        rect(cx - 30 + i * 15, 568, 6, 30, shade(CREAM, 0.82))
    rect(cx - 62, 714, 20, 180, WHITE, 70)           # bottle highlight
    # label with a tomato
    rrect(cx - 58, 800, 116, 96, 18, CREAM)
    circle(cx, 840, 27, RED)
    polygon([(cx - 14, 818), (cx + 14, 818), (cx, 830)], PICKLE_D)
    rect(cx - 34, 876, 68, 8, shade(CREAM, 0.78))
    # nervous face: wide eyes darting at the cheese, wobbly mouth
    eye(cx - 34, 744, 19, look_x=-8, look_y=-2)
    eye(cx + 34, 744, 19, look_x=-8, look_y=-2)
    arc(cx - 34, 714, 21, 12, 200, 330, 6, INK)      # worried brows
    arc(cx + 34, 714, 21, 12, 210, 340, 6, INK)
    pts = [(cx - 26 + i * 13, 784 + (7 if i % 2 else -7)) for i in range(5)]
    for i in range(4):
        line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], 7, INK)
    sweat_drop(cx - 88, 656, 1.15)
    sweat_drop(cx + 94, 660, 0.95)
    sweat_drop(cx + 84, 728, 0.8)


# ---------------------------------------------------------------- table+props
def draw_table():
    cx, cy = 512, 682
    shadow(cx, 802, 330, 34, 130)
    ellipse(cx, cy + 16, 344, 118, shade(SHELF_EDGE, 0.75))   # plate underside
    ellipse(cx, cy, 344, 118, (238, 244, 246))                # plate rim
    ellipse(cx, cy, 344, 118, WARM, 46)                       # warm rim light
    ellipse(cx, cy - 4, 292, 94, FELT_D)                      # felt
    ellipse(cx, cy - 8, 292, 94, FELT)
    outline_ellipse(cx, cy - 8, 262, 80, 5, (240, 220, 160))  # felt ring line
    glow(cx, cy - 10, 300, 120, WARM, 66)                     # light pool
    chip_pile(cx + 44, cy - 2)
    chip_stack(272, cy + 44, RED, 5)
    chip_stack(512, cy - 80, GOLD, 4)
    chip_stack(716, cy + 44, BLUE, 5)
    chip_stack(628, cy + 72, PICKLE, 3)
    # one face-down card in the middle of the felt
    card(468, cy - 44, -24, BLUE, 40, 56)


def draw_hands():
    # thin arms reaching in, then each player's cards
    line(310, 590, 344, 556, 13, CHEESE_D)          # cheese arm
    circle(346, 554, 13, CHEESE)
    card_fan(362, 536, -12)
    line(592, 520, 618, 550, 12, shade(EGG, 0.8))   # dealer arm
    circle(620, 552, 12, EGG)
    card_fan(640, 562, 14, (INK, RED))
    line(856, 478, 752, 590, 17, PICKLE)            # pickle arm over the rim
    circle(746, 594, 13, PICKLE)
    card_fan(718, 616, 10)
    # ketchup's cards, shaking: motion arcs either side
    line(462, 798, 528, 748, 14, KETCH_D)
    circle(530, 746, 13, KETCH)
    arc(592, 730, 58, 44, -50, 50, 6, (200, 230, 245), 170)
    arc(592, 730, 74, 58, -42, 42, 6, (200, 230, 245), 110)
    card_fan(576, 730, -8, (RED, RED))


def draw_cake():
    # bottom-left corner: one slice missing, eyes shut, never touched
    cx, base = 186, 972
    shadow(cx, base + 4, 128, 18, 110)
    ellipse(cx, base - 6, 132, 24, (210, 226, 234))           # cake plate
    # body with a wedge cut out of the right side
    polygon([(cx - 104, base - 118), (cx + 104, base - 118),
              (cx + 104, base - 14), (cx - 104, base - 14)], CREAM)
    polygon([(cx - 104, base - 118), (cx + 104, base - 118),
              (cx + 20, base - 66)], PINK)                    # cut face
    polygon([(cx + 20, base - 66), (cx + 104, base - 118),
              (cx + 104, base - 14)], shade(PINK, 0.86))
    rect(cx - 104, base - 84, 208, 16, PINK)                  # filling layer
    polygon([(cx - 104, base - 118), (cx + 104, base - 118),
              (cx + 104, base - 100), (cx - 104, base - 100)],
            (255, 196, 216))                                  # frosting top
    for dx in (-78, -38, 2, 42, 80):                          # frosting drips
        circle(cx + dx, base - 100, 13, (255, 196, 216))
    for dx in (-62, -6, 52):                                  # cherries
        circle(cx + dx, base - 126, 13, RED)
        circle(cx + dx - 4, base - 130, 4, WHITE, 200)
    # the missing slice, on a little plate beside it, crumbs and all:
    # wide and clearly layered so it reads as cake, not a party hat
    ellipse(366, 966, 82, 16, (210, 226, 234))
    polygon([(304, 960), (428, 960), (366, 880)], CREAM)
    polygon([(320, 940), (412, 940), (400, 922), (332, 922)], PINK)
    polygon([(338, 916), (394, 916), (366, 880)], (255, 196, 216))
    line(304, 960, 366, 880, 5, shade(PINK, 0.82))
    line(428, 960, 366, 880, 5, shade(PINK, 0.82))
    circle(366, 874, 14, RED)
    circle(361, 869, 5, WHITE, 200)
    for dx, dy in ((-92, 4), (-64, 12), (88, 8)):
        circle(366 + dx, 964 + dy, 5, shade(CREAM, 0.8))
    # pretending to sleep
    closed_eye(cx - 52, base - 58, 15)
    closed_eye(cx + 6, base - 58, 15)
    arc(cx - 23, base - 34, 12, 9, 20, 160, 6, INK)           # tiny mouth
    circle(cx - 84, base - 40, 12, PINK, 150)
    # Zzz drift up-left into the dark wall, clear of the table rim
    zzz(cx - 62, base - 150, 0.85, (150, 208, 248))
    zzz(cx - 94, base - 190, 1.15, (150, 208, 248))
    zzz(cx - 122, base - 236, 1.45, (170, 220, 252))


def draw_milk_guard():
    # bottom-right: milk carton on guard duty with a flashlight
    cx, base = 902, 986
    # beam first (under the carton, over the shelf edge)
    polygon([(cx - 96, base - 126), (520, 786), (612, 896)],
            (255, 226, 150), 78)
    polygon([(cx - 96, base - 126), (592, 812), (650, 890)],
            (255, 238, 186), 84)
    shadow(cx, base + 2, 66, 14, 110)
    # gable-top carton
    polygon([(cx - 52, base - 196), (cx, base - 246), (cx + 52, base - 196)],
            (240, 246, 250))
    polygon([(cx, base - 246), (cx + 52, base - 196), (cx + 52, base),
             (cx, base)], shade((240, 246, 250), 0.88))
    rect(cx - 52, base - 196, 52, 196, WHITE)
    rect(cx - 52, base - 120, 104, 44, BLUE)                  # label band
    circle(cx, base - 98, 17, WHITE)
    circle(cx, base - 98, 11, BLUE)
    line(cx, base - 246, cx, base - 196, 5, (190, 205, 218))
    # stern guard face, eyes on the game
    eye(cx - 22, base - 158, 13, look_x=-5, look_y=2)
    eye(cx + 24, base - 158, 13, look_x=-5, look_y=2)
    line(cx - 38, base - 182, cx - 8, base - 172, 7, INK)     # angled brows
    line(cx + 40, base - 182, cx + 10, base - 172, 7, INK)
    line(cx - 14, base - 132, cx + 16, base - 132, 7, INK)    # flat mouth
    # flashlight in a little arm, aimed at the table
    line(cx - 48, base - 92, cx - 74, base - 116, 12, shade(WHITE, 0.85))
    polygon([(cx - 96, base - 140), (cx - 62, base - 128),
             (cx - 66, base - 104), (cx - 92, base - 112)], INK)
    ellipse(cx - 94, base - 126, 10, 16, (255, 240, 190))
    circle(cx - 94, base - 126, 6, WHITE)


# -------------------------------------------------------------------- render
def render():
    draw_fridge()
    draw_top_shelf()
    draw_clock()
    glow(884, 104, 340, 290, WARM, 110)        # bulb halo over the back wall
    glow(512, 640, 520, 360, WARM, 42)         # gentle warm wash on the game
    shelf(786)                                  # main shelf the game sits on
    draw_egg()
    draw_cheese()
    draw_pickle()
    draw_table()
    draw_hands()
    draw_ketchup()                              # foreground player
    # lower shelf: cake corner + milk guard, dimmer than the game
    rect(38, 842, 948, 132, (6, 26, 42), 90)
    draw_cake()
    draw_milk_guard()
    shelf(974, front_h=16)                      # fridge floor
    draw_bulb()                                 # bulb on top of its own halo
    # cold vignette in the far corners
    glow(0, 1024, 420, 320, (3, 14, 26), 90)
    glow(1024, 1024, 420, 320, (3, 14, 26), 70)
    glow(0, 0, 380, 300, (3, 14, 26), 70)


def downsample():
    """Box-downsample the 2048 framebuffer to 1024x1024 RGB bytes."""
    out = bytearray(1024 * 1024 * 3)
    stride = W * 3
    for y in range(1024):
        r0 = fb[(2 * y) * stride:(2 * y) * stride + stride]
        r1 = fb[(2 * y + 1) * stride:(2 * y + 1) * stride + stride]
        row = bytearray(1024 * 3)
        for x in range(1024):
            i = x * 6
            o = x * 3
            row[o] = (r0[i] + r0[i + 3] + r1[i] + r1[i + 3] + 2) // 4
            row[o + 1] = (r0[i + 1] + r0[i + 4] + r1[i + 1] + r1[i + 4] + 2) // 4
            row[o + 2] = (r0[i + 2] + r0[i + 5] + r1[i + 2] + r1[i + 5] + 2) // 4
        out[y * 3072:(y + 1) * 3072] = row
    return bytes(out)


def png_bytes(rgb, width=1024, height=1024):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)                           # filter: none
        raw += rgb[y * stride:(y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else "/output/entry.png"
    render()
    data = png_bytes(downsample())
    directory = os.path.dirname(out_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    main()
