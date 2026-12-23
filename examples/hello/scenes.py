"""Scenes for the hello example. t = design time (warped to your voice), rt = real time."""
from vf.draw import *

W, H, FPS = 1920, 1080, 60
DESIGN_DUR = 14.0
STEPS = [(4.0, "script.txt", "you write", BLUE), (5.2, "recorder", "you read", AMBER), (7.0, "forge build", "it edits", GREEN)]


def render(ctx, t, rt):
    dot_background(ctx, W, H)
    a = out3(prog(t, 0.4, 1.4)) * (1 - io(prog(t, 3.4, 3.9)))
    text(ctx, "Made from a text file", 960, 540, 110, TEXT, a, SANS, True, "c")
    line(ctx, 610, 610, 610 + 700 * out5(prog(t, 1.0, 2.2)), 610, GREEN, a, 6)

    b = 1 - io(prog(t, 10.4, 10.9))
    y = 540
    if t >= 5.8:
        stream(ctx, [[(430, y), (960, y), (1490, y)]], rt, 300, GREEN, out3(prog(t, 5.8, 6.4)) * b)
    for i, (at, title, sub, color) in enumerate(STEPS):
        e = out3(prog(t, at, at + 0.6)) * b
        x = 200 + i * 530
        box(ctx, x, y - 110, 460, 220, 28, PANEL, color, 5, e)
        text(ctx, title, x + 230, y, 50, TEXT, e, MONO, True, "c")
        text(ctx, sub, x + 230, y + 62, 32, MUTED, e, SANS, False, "c")

    c = out3(prog(t, 11.0, 11.8))
    text(ctx, "No video editor needed.", 960, 560, 96, GREEN, c, SANS, True, "c")
