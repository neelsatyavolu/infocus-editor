"""An anchor taken off the virtual set they were filmed on, where that set is the window's blue sky.

The switcher keyed the anchor over the set, so hair holds the sky: a cyan line round it, and blue all through hair it
keyed half see-through (10-30-2026, moved onto the Halloween set). The sky behind each pixel is known exactly (the set
image), so how much of its blue a pixel holds, against the anchor's own colour close by, says how much is sky. That
share is taken out as in green_key.py. Everywhere else the matte and colour from anchor_alpha.py stand.
"""
import cv2
import numpy as np

from green_key import _box, _colour, _enlarged, _nearest_colour, _ramp, _shrunk

SKY = (22, 40)                 # how colourful the set has to be behind a pixel before its colour can tell them apart
OWN = 0.22                     # a pixel holding less of the sky's colour than this is the anchor's own colour
CLEAN = (0.06, 0.92)           # sky share under and over which a pixel is all anchor or all sky (compression noise)
INSIDE_PX = 15                 # this far inside Vision's matte an anchor is solid
GONE = (0.6, 0.85)             # ...unless this much of a pixel is sky: a real gap in the hair
REACH_PX = 121                 # how far in from the outline hair can be see-through


def cut_out(frame, a, vis, behind, up):
    """(share, alpha) like green_key.cut_out. `a` is alpha_for's matte, `behind` the set as it was filmed, `up` 1 by
    row where there may be hair (above the chin), 0 below."""
    f, b = frame.astype(np.float32), behind.astype(np.float32)
    tint = b - b.mean(axis=2, keepdims=True)
    strength = np.sqrt((tint * tint).sum(axis=2))
    solid = cv2.erode((a > 0.5).astype(np.uint8), _box(REACH_PX), borderType=cv2.BORDER_CONSTANT, borderValue=1)
    blue = b[..., 2] > np.maximum(b[..., 0], b[..., 1])            # the window's sky, not the tree or the roofs in it
    here = _ramp(strength * blue, *SKY) * up * (1 - cv2.GaussianBlur(solid.astype(np.float32), (0, 0), 8))
    if not (here > 0).any():
        return None
    axis = tint / np.maximum(strength, 1)[..., None]
    held = ((f - f.mean(axis=2, keepdims=True)) * axis).sum(axis=2) / np.maximum(strength, 1)
    own = _nearest_colour(_shrunk(frame).astype(np.float32), cv2.erode(((held < OWN) & (a > 0.9)).astype(np.uint8), _box(5)))
    if own is None:
        return None
    own = _enlarged(own, vis.shape)
    base = np.clip(((own - own.mean(axis=2, keepdims=True)) * axis).sum(axis=2) / np.maximum(strength, 1), -2, 0.5)
    left = np.clip((held - base) / (1 - base), 0, 1)
    left = np.clip((left - CLEAN[0]) / (CLEAN[1] - CLEAN[0]), 0, 1)
    near = cv2.GaussianBlur(cv2.dilate((vis > 0.25).astype(np.uint8), _box(17)).astype(np.float32), (15, 15), 0)
    share = _colour(f, left, b, own, np.zeros_like(left))
    # Well inside the anchor nothing is really see-through: the switcher keyed that hair away. It gets its own colour
    # back in full, unless there's hardly any of it left to go by.
    inside = cv2.GaussianBlur(cv2.erode((vis > 0.5).astype(np.uint8), _box(INSIDE_PX)).astype(np.float32), (0, 0), 4)
    kept = left * (1 - inside * (1 - _ramp(left, *GONE)))
    share *= ((1 - kept) / np.maximum(1 - left, 1 - GONE[1]))[..., None]
    return share * near[..., None], (1 - kept) * near, here
