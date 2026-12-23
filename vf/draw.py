"""videoforge drawing library: palette, easing, text, shapes, icons, packets.
Chapters do `from vf.draw import *`."""
import math
import random

import cairo

# ---- palette (flat, muted) -------------------------------------------------
BG = (0.078, 0.090, 0.110)
PANEL = (0.110, 0.125, 0.153)
PANEL2 = (0.140, 0.158, 0.192)
LINE = (0.200, 0.225, 0.268)
ICON = (0.420, 0.463, 0.525)
TEXT = (0.910, 0.918, 0.929)
MUTED = (0.541, 0.576, 0.627)
GREEN = (0.298, 0.765, 0.541)
RED = (0.898, 0.376, 0.302)
BLUE = (0.357, 0.612, 0.961)
AMBER = (0.878, 0.631, 0.227)
SANS = "Adwaita Sans"
MONO = "JetBrainsMono Nerd Font"


# ---- math helpers ----------------------------------------------------------
def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def prog(t, a, b):
    return clamp((t - a) / (b - a)) if b > a else (1.0 if t >= a else 0.0)


def io(x):
    x = clamp(x)
    return 4 * x ** 3 if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2


def out3(x):
    return 1 - (1 - clamp(x)) ** 3


def out5(x):
    return 1 - (1 - clamp(x)) ** 5


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c1, c2, t):
    return tuple(lerp(a, b, t) for a, b in zip(c1, c2))


def window(t, a, b, fi=0.4, fo=0.3):
    """alpha that fades in at a and out ending at b"""
    return out3(prog(t, a, a + fi)) * (1 - prog(t, b - fo, b))


# ---- drawing helpers -------------------------------------------------------
def col(ctx, c, a=1.0):
    ctx.set_source_rgba(c[0], c[1], c[2], a)


def text(ctx, s, x, y, size, c=TEXT, a=1.0, fam=SANS, bold=False, align="l", spacing=0.0):
    ctx.select_font_face(fam, cairo.FONT_SLANT_NORMAL,
                         cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    if spacing:
        w = sum(ctx.text_extents(ch).x_advance + spacing for ch in s) - spacing
    else:
        w = ctx.text_extents(s).x_advance
    if align == "c":
        x -= w / 2
    elif align == "r":
        x -= w
    col(ctx, c, a)
    if spacing:
        cx = x
        for ch in s:
            ctx.move_to(cx, y)
            ctx.show_text(ch)
            cx += ctx.text_extents(ch).x_advance + spacing
    else:
        ctx.move_to(x, y)
        ctx.show_text(s)
    ctx.new_path()
    return w


def rrect(ctx, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    ctx.close_path()


def box(ctx, x, y, w, h, r, fill=PANEL, stroke=ICON, lw=3, a=1.0):
    rrect(ctx, x, y, w, h, r)
    if fill is not None:
        col(ctx, fill, a)
        if stroke is not None:
            ctx.fill_preserve()
        else:
            ctx.fill()
    if stroke is not None:
        col(ctx, stroke, a)
        ctx.set_line_width(lw)
        ctx.stroke()


def chip(ctx, cx, cy, label, color, a=1.0, size=22, fam=MONO, pad=18, h=40):
    ctx.select_font_face(fam, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(size)
    w = ctx.text_extents(label).x_advance + pad * 2
    rrect(ctx, cx - w / 2, cy - h / 2, w, h, h / 2)
    col(ctx, color, 0.16 * a)
    ctx.fill_preserve()
    col(ctx, color, a)
    ctx.set_line_width(2)
    ctx.stroke()
    text(ctx, label, cx, cy + size * 0.35, size, color, a, fam, True, "c")
    return w


def line(ctx, x1, y1, x2, y2, c, a=1.0, lw=3, dash=None, cap=cairo.LINE_CAP_ROUND):
    col(ctx, c, a)
    ctx.set_line_width(lw)
    ctx.set_line_cap(cap)
    ctx.set_dash(dash or [])
    ctx.move_to(x1, y1)
    ctx.line_to(x2, y2)
    ctx.stroke()
    ctx.set_dash([])


# ---- icons -----------------------------------------------------------------
def icon_server(ctx, cx, cy, leds, a=1.0):
    y0 = cy - 129
    for i in range(3):
        y = y0 + i * 90
        box(ctx, cx - 110, y, 220, 78, 10, PANEL2, ICON, 3, a)
        lc, la = leds[i]
        ctx.arc(cx - 110 + 26, y + 39, 6.5, 0, math.tau)
        col(ctx, lc, la * a)
        ctx.fill()
        line(ctx, cx - 50, y + 29, cx + 80, y + 29, LINE, a, 3)
        line(ctx, cx - 50, y + 49, cx + 40, y + 49, LINE, a, 3)


def icon_router(ctx, cx, cy, a=1.0, led=GREEN):
    for dx in (-78, 78):
        line(ctx, cx + dx, cy - 28, cx + dx, cy - 86, ICON, a, 3)
        ctx.arc(cx + dx, cy - 90, 6, 0, math.tau)
        col(ctx, ICON, a)
        ctx.fill()
    box(ctx, cx - 120, cy - 28, 240, 56, 12, PANEL2, ICON, 3, a)
    for i in range(3):
        ctx.arc(cx - 78 + i * 28, cy, 5.5, 0, math.tau)
        col(ctx, led if i < 2 else MUTED, a)
        ctx.fill()
    for i in range(4):
        rrect(ctx, cx + 20 + i * 20, cy - 9, 13, 18, 3)
        col(ctx, LINE, a)
        ctx.fill()


def icon_cloud(ctx, cx, cy, s=1.0, a=1.0):
    shapes = [(-70, 18, 44), (-22, -14, 58), (38, -4, 50), (78, 22, 36)]
    for lw, c in ((9, ICON), (0, PANEL2)):
        for ox, oy, r in shapes:
            ctx.arc(cx + ox * s, cy + oy * s, r * s, 0, math.tau)
            if lw:
                col(ctx, c, a)
                ctx.set_line_width(lw)
                ctx.stroke()
            else:
                col(ctx, c, a)
                ctx.fill()
        rrect(ctx, cx - 70 * s, cy + 14 * s, 148 * s, 40 * s, 18 * s)
        if lw:
            col(ctx, c, a)
            ctx.set_line_width(lw)
            ctx.stroke()
        else:
            col(ctx, c, a)
            ctx.fill()


def icon_laptop(ctx, cx, cy, a=1.0):
    box(ctx, cx - 100, cy - 80, 200, 126, 12, PANEL2, ICON, 3, a)
    line(ctx, cx - 70, cy - 52, cx - 20, cy - 52, LINE, a, 3)
    line(ctx, cx - 70, cy - 32, cx + 30, cy - 32, LINE, a, 3)
    box(ctx, cx - 130, cy + 54, 260, 16, 8, PANEL2, ICON, 3, a)


def icon_bot(ctx, cx, cy, a=1.0, c=RED):
    line(ctx, cx, cy - 12, cx, cy - 22, c, a, 3)
    ctx.arc(cx, cy - 25, 3.5, 0, math.tau)
    col(ctx, c, a)
    ctx.fill()
    box(ctx, cx - 17, cy - 12, 34, 26, 7, PANEL, c, 3, a)
    for dx in (-7, 7):
        ctx.arc(cx + dx, cy, 3.2, 0, math.tau)
        col(ctx, c, a)
        ctx.fill()


def icon_lock(ctx, cx, cy, s=1.0, c=BLUE, a=1.0):
    col(ctx, c, a)
    ctx.set_line_width(5 * s)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.new_path()
    ctx.arc(cx, cy - 10 * s, 12 * s, math.pi, 0)
    ctx.stroke()
    rrect(ctx, cx - 18 * s, cy - 10 * s, 36 * s, 28 * s, 6 * s)
    col(ctx, c, a)
    ctx.fill()
    ctx.arc(cx, cy + 3 * s, 3.5 * s, 0, math.tau)
    col(ctx, PANEL, a)
    ctx.fill()


def icon_globe(ctx, cx, cy, r, c=ICON, a=1.0):
    col(ctx, c, a)
    ctx.set_line_width(3)
    ctx.new_path()
    ctx.arc(cx, cy, r, 0, math.tau)
    ctx.stroke()
    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(0.45, 1)
    ctx.new_path()
    ctx.arc(0, 0, r, 0, math.tau)
    ctx.restore()
    ctx.stroke()
    line(ctx, cx - r, cy, cx + r, cy, c, a, 3)


def zone(ctx, x, y, w, h, label, a=1.0):
    rrect(ctx, x, y, w, h, 22)
    col(ctx, LINE, a)
    ctx.set_line_width(2.5)
    ctx.set_dash([12, 10])
    ctx.stroke()
    ctx.set_dash([])
    text(ctx, label, x + 28, y + 44, 20, MUTED, a, MONO, True, spacing=3)


# ---- geometry helpers ------------------------------------------------------
def poly_len(pts):
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def poly_at(pts, d):
    for i in range(len(pts) - 1):
        seg = math.dist(pts[i], pts[i + 1])
        if d <= seg or i == len(pts) - 2:
            f = clamp(d / seg) if seg else 0
            return (lerp(pts[i][0], pts[i + 1][0], f), lerp(pts[i][1], pts[i + 1][1], f))
        d -= seg
    return pts[-1]


def packet(ctx, pts, t, t0, speed, c, a=1.0, size=13):
    """draw a small packet moving along pts, with a short fading trail.

    RULE (packets and lines): a packet that crosses a node (router, proxy, server...) is ONE packet on ONE
    route: pass the whole route in `pts` (edge of A -> centre of node -> edge of B) so it travels at one speed
    and arrives on line 2 exactly when it leaves line 1. Never draw line 1 and line 2 with separate packet()
    calls or separate random timers, and use stream() for repeating traffic. Draw packets BEFORE the node box
    so the opaque box hides the packet while it is 'inside' the node."""
    L = poly_len(pts)
    d = (t - t0) * speed
    if d < 0 or d > L:
        return
    for k in range(4, -1, -1):
        dd = d - k * 15
        if dd < 0:
            continue
        x, y = poly_at(pts, dd)
        s = size * (1 - 0.12 * k)
        rrect(ctx, x - s / 2, y - s / 2, s, s, 3)
        col(ctx, c, a * (1 - 0.2 * k) * (1 if k == 0 else 0.55))
        ctx.fill()




_bgcache = {}


def dot_background(ctx, w=1920, h=1080):
    """Dark flat background with a faint dot grid (cached)."""
    if (w, h) not in _bgcache:
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
        c = cairo.Context(s)
        col(c, BG)
        c.paint()
        col(c, LINE, 0.55)
        for gx in range(48, w, 48):
            for gy in range(48, h, 48):
                c.rectangle(gx - 1, gy - 1, 2, 2)
        c.fill()
        _bgcache[(w, h)] = s
    ctx.set_source_surface(_bgcache[(w, h)], 0, 0)
    ctx.paint()


def stream(ctx, routes, rt, speed, c, a=1.0, size=13, gap=0.7):
    """Steady repeating traffic. Each packet follows one whole route (a polyline through its nodes), so what
    leaves a node is the same packet that arrived. Packets take the routes in turn (routes[0], routes[1], ...),
    deterministically, so the pattern repeats cleanly and never depends on random per-segment timers.
    `rt` is real time (use it for always-moving background). Draw before the node boxes."""
    import math as _m
    L = max(poly_len(r) for r in routes)
    n = max(2, _m.ceil(L / speed / gap) + 1)
    period = n * gap
    for k in range(n):
        u = (rt - k * gap) % period
        cycle = int((rt - k * gap) // period)
        pts = routes[(k + cycle * n) % len(routes)]
        if u * speed <= poly_len(pts):
            packet(ctx, pts, u, 0.0, speed, c, a, size)
