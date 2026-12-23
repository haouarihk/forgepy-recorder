"""Scenes for {{ID}}.  Contract used by the framework:
   W, H, FPS, DESIGN_DUR   canvas size, frame rate, length of the design timeline (s)
   render(ctx, t, rt)      draw one frame. t = design time (warped to the narration), rt = real time
                           (use rt for always-moving background such as streams of packets)
   events()                optional: [(design_time, "pack/sound", gain_db), ...]
   on_warp(w)              optional: called once with the time map; w.new(design_t) -> real time
"""
from vf.draw import *

W, H, FPS = 1920, 1080, 60
DESIGN_DUR = 6.0


def render(ctx, t, rt):
    col(ctx, BG)
    ctx.paint()
    a = out3(prog(t, 0.5, 1.2))
    text(ctx, "Hello", 160, 540, 120, TEXT, a, SANS, True)
    line(ctx, 160, 580, 160 + 400 * out5(prog(t, 0.8, 1.8)), 580, GREEN, a, 5)
