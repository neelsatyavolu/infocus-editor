"""The anchors cut out of a raw green-screen frame, ready to lay over another set.

An edge pixel is part anchor and part screen. Keeping its colour and only making it see-through leaves the screen in
it: a brown line round a red hat, a pale one round white fur (12-04 and 12-09-2026). So the two are told apart: the
screen's own colour is read around the anchor, the anchor's own colour just inside the outline, and what a pixel holds
between them says how much of each it is. The screen's share is then taken out of the colour as well as the alpha.

- cut_out: (the anchors' share of every pixel, alpha), to be used as `share + new_set * (1 - alpha)`
- spread: every pixel given the colour of the nearest chosen ones

A shadow on the green tablecloth is plain key, only darker. It comes back as alpha with no colour of its own, so it
darkens the new table instead of being cut out in pieces.
"""
import cv2
import numpy as np

from green_screen import (CLOTH_REL, CORE_PX, INNER_PX, KEY_HI, NEAR_PX, PROTECT, SHADOW_FROM, attached,
                          cloth_green, dark_cloth, key_lead, lead)

SMALL = 4                      # the screen's and the anchor's colours vary slowly: read at a quarter of the size
PLAIN = 0.72                   # lead over the key's own from which a pixel well off the anchors is plain screen
SOLID_LEFT = 0.5               # a pixel with less of the screen's green than this...
SOLID_PURE = 0.62              # ...and of a hue this far from it is the anchor's own colour
CLEAN = (0.05, 0.95)           # screen share under and over which a pixel is all anchor or all screen (noise)
SOFT = 0.12                    # half the width of the ramps round green_screen's PROTECT and CLOTH_REL
SHADOW_PURE = (0.66, 0.84)     # hue, as a share of the screen's own, over which a dark pixel on the table is shadow
SHADOW_LIT = (0.4, 0.88)       # the darkest a shadow makes the new table, and the share from which there's none
BRIGHTER = 1.3                 # an edge pixel is at most this much brighter than the anchor just inside it
RIM_PX = 81                    # when nobody wears green, green this near an anchor's outline is the tablecloth's light...
PATCH_PX = 31                  # ...and further in only a patch this thick is theirs (a logo, not a sliver of screen)
LUMA = np.float32([0.2126, 0.7152, 0.0722])
GREEN_OVER = np.float32([[-0.5, 1, -0.5]])


def cut_out(frame, vis, key=None, clothes=True):
    """(share, alpha) for a green-screen frame: float RGB already multiplied by alpha, and alpha 0..1. `vis` is
    Vision's matte (who to keep), `key` the take's key_lead, `clothes` whether anyone wears green (wears_green)."""
    if not (vis > 0.25).any():
        return np.zeros(frame.shape, np.float32), np.zeros(vis.shape, np.float32)
    f = frame.astype(np.float32)
    rel = lead(frame) / max(1.0, float(key if key is not None else key_lead(frame)))
    small = _shrunk(frame).astype(np.float32)
    screen, table = _screen(small, rel, vis)
    if screen is None:                                          # no screen in sight: nothing to take out
        return f * vis[..., None], vis.astype(np.float32)
    green, full = _green(f), np.maximum(_green(screen), 12)
    pure = _purity(f, green, screen, full)
    body = cv2.erode(((green < SOLID_LEFT * full) & (pure < SOLID_PURE)).astype(np.uint8), _box(9))
    anchor = _nearest_colour(small, body * (vis > 0.3))
    if anchor is None:
        return np.zeros(frame.shape, np.float32), np.zeros(vis.shape, np.float32)
    anchor = _enlarged(anchor, vis.shape)
    own = np.clip(_green(anchor), -220, 0.5 * full)
    left = np.clip((green - own) / (full - own), 0, 1)          # how much of the screen is left in each pixel

    cloth = _cloth(frame, rel, vis) if clothes else _logo(frame, small, rel, vis)      # None: nobody has any green on
    left *= 1 - _surely_anchor(rel, vis, body, cloth)
    left = np.clip((left - CLEAN[0]) / (CLEAN[1] - CLEAN[0]), 0, 1)
    near = np.maximum(cv2.dilate((vis > 0.25).astype(np.uint8), _box(NEAR_PX)), attached(rel, vis))
    near = cv2.GaussianBlur(near.astype(np.float32), (15, 15), 0)
    keep = near.copy()                                          # what the colour is multiplied by: none in a shadow
    top = int(np.argmax(table[:, 0] > 0))                       # shadows fall on the table only
    if table[top, 0] > 0:
        first = max(0, top - 12)                                # (the blurs reach a little way up)
        low = slice(first, None)
        shadow = _ramp(cv2.GaussianBlur(pure[low], (0, 0), 1.5), *SHADOW_PURE) * table[low] \
            * (1 - _ramp(cv2.GaussianBlur(vis[low], (0, 0), 2), 0.35, 0.75))
        if cloth is not None:
            shadow *= 1 - cloth[low]
        lit = np.clip(cv2.GaussianBlur(left[low], (0, 0), 2) / SHADOW_LIT[1], SHADOW_LIT[0], 1)
        left[low] += (lit - left[low]) * shadow
        keep[low] *= 1 - shadow
    keep *= left < 1
    share = _colour(f, left, screen, anchor, cloth)
    share *= keep[..., None]
    return share, (1 - left) * near


def spread(img, weight):
    """`img` with every pixel given the colour of the nearest ones with weight: averaged down until each hole has
    some, then back up. None when nothing has weight."""
    if not weight.any():
        return None
    levels = [(img * weight[..., None], weight)]
    while min(levels[-1][1].shape) >= 4:
        c, w = (cv2.pyrDown(x) for x in levels[-1])
        gain = np.minimum(1, w * 4) / np.maximum(w, 1e-6)       # a little is enough: the nearest colour, not a mean
        levels.append((c * gain[..., None], w * gain))
    c, w = levels[-1]
    whole = float(w.sum())
    out = np.broadcast_to(c.sum(axis=(0, 1)) / whole if whole else c[0, 0], c.shape).astype(np.float32)
    for c, w in levels[::-1]:
        if out.shape[:2] != w.shape:
            out = cv2.pyrUp(out, dstsize=w.shape[::-1])
        has = np.minimum(w, 1)[..., None]
        out = c / np.maximum(w, 1e-6)[..., None] * has + out * (1 - has)
    return out.astype(np.float32)


def _box(k):
    return np.ones((k, k), np.uint8)


def _ramp(x, lo, hi):
    t = np.clip((x - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def _green(f):
    """Green over red and blue's mean. Unlike the lead over the brighter of them it mixes in proportion, so half a
    screen pixel over skin reads as half."""
    return cv2.transform(f, GREEN_OVER)


def _purity(f, green, screen, full):
    """How near a pixel's hue is to the screen's, whatever its brightness (0 for near-black, which has none)."""
    hue = np.maximum(green, 0) / np.maximum(f[..., 1], 1)
    return np.clip(hue / np.maximum(full / np.maximum(screen[..., 1], 1), 0.1), 0, 1.2) \
        * np.clip((f[..., 1] - 12) / 12, 0, 1)


def _shrunk(img):
    h, w = img.shape[:2]
    return cv2.resize(img, (max(1, w // SMALL), max(1, h // SMALL)), interpolation=cv2.INTER_AREA)


def _nearest_colour(small, chosen):
    """The colour of the nearest chosen pixels (`chosen` in full size, 0 or 1), at 1/SMALL of the size, or None."""
    return spread(small, (_shrunk(chosen.astype(np.uint8) * 255) >= 253).astype(np.float32))


def _enlarged(small, shape):
    return cv2.resize(small, shape[::-1], interpolation=cv2.INTER_LINEAR)


def _screen(small, rel, vis):
    """(the screen's colour behind every pixel, 0..1 where the picture is the table), or (None, None). On the table
    it's read past the shadows, which would otherwise pass for a darker screen."""
    h, w = vis.shape
    small = _nearest_colour(small, cv2.erode(((rel > PLAIN) & (vis < 0.1)).astype(np.uint8), _box(5)))
    if small is None:
        return None, None
    half = tuple(max(1, n // 2) for n in small.shape[1::-1])
    half = cv2.GaussianBlur(cv2.resize(small, half, interpolation=cv2.INTER_AREA), (0, 0), 1)
    past = cv2.GaussianBlur(cv2.morphologyEx(half, cv2.MORPH_CLOSE,
                                             cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21))), (0, 0), 2)
    rows = np.flatnonzero((vis > 0.25).any(axis=1))
    top = float(rows[0] + SHADOW_FROM * (rows[-1] - rows[0]))   # (a numpy number here would make everything 64-bit: slow)
    table = np.clip((np.arange(h, dtype=np.float32) - top) / 60, 0, 1)[:, None]
    at = cv2.resize(table, (1, small.shape[0]), interpolation=cv2.INTER_AREA).reshape(-1, 1, 1)
    small = small * (1 - at) + _enlarged(past, small.shape[:2]) * at
    return _enlarged(small, (h, w)), np.broadcast_to(table, (h, w))


def _cloth(frame, rel, vis):
    """0..1 where somebody's own green clothes are: green_screen's two tests, inside Vision's matte only."""
    found = np.maximum(cloth_green(frame) * (rel < KEY_HI), dark_cloth(frame, rel)) * (vis > 0.5)
    return cv2.GaussianBlur(cv2.morphologyEx(found.astype(np.float32), cv2.MORPH_CLOSE, _box(9)), (5, 5), 0)


def _logo(frame, small, rel, vis):
    """0..1 where a green patch well inside an anchor is their own though nobody wears green: nowhere near plain key
    or the edge of the picture, where it's the tablecloth. None when there's none, as nearly always."""
    deep = cv2.erode(((_shrunk(vis) > 0.4) & (_shrunk(rel) < PROTECT + 0.05)).astype(np.uint8), _box(RIM_PX // SMALL - 3),
                     borderType=cv2.BORDER_CONSTANT, borderValue=0)              # a quick look at the small picture first
    if not (deep.any() and cv2.erode((cloth_green(small) * deep > 0).astype(np.uint8), _box(PATCH_PX // SMALL - 2)).any()):
        return None
    inside = cv2.erode(((vis > 0.5) & (rel < PROTECT)).astype(np.uint8), _box(RIM_PX), borderType=cv2.BORDER_CONSTANT,
                       borderValue=0)
    rows, cols = np.flatnonzero(inside.any(axis=1)), np.flatnonzero(inside.any(axis=0))
    if not len(rows):
        return None
    box = (slice(rows[0], rows[-1] + 1), slice(cols[0], cols[-1] + 1))
    green = (cloth_green(frame[box]) * inside[box] * 255).astype(np.uint8)
    patch = cv2.GaussianBlur(cv2.morphologyEx(green, cv2.MORPH_OPEN, _box(PATCH_PX)), (5, 5), 0)
    if not patch.any():
        return None
    out = np.zeros(vis.shape, np.float32)
    out[box] = patch.astype(np.float32) / 255
    return out


def _surely_anchor(rel, vis, body, cloth):
    """0..1 where a pixel is all anchor whatever its colour says: deep inside Vision's matte and not plainly the key,
    or well inside an area of the anchor's own colour."""
    person = (vis > 0.5).astype(np.uint8)
    keep = cv2.GaussianBlur(cv2.erode(body, _box(5)).astype(np.float32), (0, 0), 2.2)
    for px, most in ((INNER_PX, PROTECT), (CORE_PX, CLOTH_REL)):
        inside = cv2.GaussianBlur(cv2.erode(person, _box(px)).astype(np.float32), (9, 9), 0)
        keep = np.maximum(keep, inside * (1 - _ramp(rel, most - SOFT, most + SOFT)))
    return keep if cloth is None else np.maximum(keep, cloth)


def _colour(f, left, screen, anchor, cloth):
    """The anchor's share of each pixel, without the screen's share or its light. Along the outline the hue comes from
    the anchor just inside it (the camera's own colour there is smeared with the screen's) and the brightness from the
    pixel, so hair and fur keep their detail."""
    out = left[..., None] * screen
    out = cv2.max(cv2.subtract(f, out, dst=out), 0.0, dst=out)
    share = out.copy() if cloth is not None else None
    out[..., 1] = cv2.min(out[..., 1], (out[..., 0] + out[..., 2]) / 2)
    rim = cv2.dilate((left > 0.35).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    edge = np.maximum(_ramp(left, 0.04, 0.3), cv2.GaussianBlur(rim.astype(np.float32), (5, 5), 0))
    at = np.nonzero((edge > 0) & (left < 1))                    # the outline only: a few percent of the picture
    hue = anchor[at]
    hue[:, 1] = np.minimum(hue[:, 1], (hue[:, 0] + hue[:, 2]) / 2)
    luma = np.maximum(hue @ LUMA, 4)
    bright = np.minimum(out[at] @ LUMA, (1 - left[at]) * luma * BRIGHTER + 2)
    e = edge[at][:, None]
    out[at] = out[at] * (1 - e) + np.minimum(hue * (bright / luma)[:, None], 255) * e
    if cloth is not None:
        out += (share - out) * cloth[..., None]
    return out
