"""Piecewise-linear map between the design timeline (old) and the real, narrated timeline (new)."""


class Warp:
    def __init__(self, anchors=None):
        self.pts = [tuple(a) for a in anchors] if anchors else []

    def old(self, t_new):
        p = self.pts
        if not p:
            return t_new
        if t_new <= p[0][1]:
            return p[0][0] + (t_new - p[0][1])
        for (o0, n0), (o1, n1) in zip(p, p[1:]):
            if t_new <= n1:
                return o0 + (t_new - n0) * (o1 - o0) / (n1 - n0)
        return p[-1][0] + (t_new - p[-1][1])

    def new(self, t_old):
        p = self.pts
        if not p:
            return t_old
        if t_old <= p[0][0]:
            return p[0][1] + (t_old - p[0][0])
        for (o0, n0), (o1, n1) in zip(p, p[1:]):
            if t_old <= o1:
                return n0 + (t_old - o0) * (n1 - n0) / (o1 - o0)
        return p[-1][1] + (t_old - p[-1][0])
