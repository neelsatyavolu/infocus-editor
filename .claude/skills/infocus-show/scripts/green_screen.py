"""Raw green-screen camera feeds: the studio cameras recorded without the switcher's virtual set, the anchors in
front of a chroma-key green. There's no picture of the set in them at all, so they're always re-composited.

- greenness / key_mask: how key-green each pixel is (green well above red and blue)
- is_green: whether a frame (or a take's background) is a green screen
- green_camera: which camera a green frame is from, by where the people sit (two: M; one on the right: L, whose TV
  is on the left; one on the left: R)
- green_alpha / despill: the anchors' alpha by chroma key, limited to the people Vision found, and the green spill
  pulled out of their edges

Tuned on the first real green-screen recording (InFocus Show 11-20-2026, three cameras at a green table): its key
leads by about 50-60 and the tablecloth, lit brighter, by about 80.
"""
import cv2
import numpy as np

from anchor_alpha import guided

GREEN_LEAD = 60                # 8-bit: how far green rises above red and blue on a well-lit key (greenness 1)
GREEN_MIN = 50                 # a key pixel's green is at least this bright (dark green-greys aren't the key)
KEY_MIN = 0.5                  # greenness from which a pixel is the key, for the share tests
GREEN_SHARE = 0.3              # a frame (or the background around the anchors) this much key is a green screen
KEY_LO, KEY_HI = 0.2, 0.8      # lead over the key's own: below LO solid anchor, above HI pure key, between soft edge
PROTECT = 0.9                  # deep inside Vision's matte the anchor stays only where the lead is under this: the
                               # key showing between the arms and the body, or the tablecloth under them, still goes
SHADOW_HUE = (1.75, 2.0)       # green over the brighter of red and blue: from LO a dark pixel starts being key, by
                               # HI it's key. The arms' contact shadow on the green tablecloth (19, 39, 17) measures
                               # about 2, the cloth 2.1; skin, dark hair with spill and black clothes 1.2-1.4, and a
                               # dark green knit (36, 72, 46) 1.57: from 1.5 its sleeve's edge frayed (12-11-2026)
SHADOW_BLUR = 9                # px box the shadow's hue is read over (the sleeves' shadow fades through the noise)
SHADOW_LEAD = 12              # ...and only where green leads by this much (near-black noise isn't a shadow)
SHADOW_MAX_G = 75             # ...and only where it's dark: a lighter green yarn (38, 117, 67) has the shadow's hue
                              # too (12-11-2026), but a shadow on the cloth never gets this bright
SHADOW_FROM = 0.5             # ...and only below this share of the anchor's height (Vision's matte): shadows lie on
                              # the table, and spill-lit hair at the top of the head (25, 50, 24) has their hue
DARK_CLOTH = (0.55, 0.7)       # of the key's own green: inside Vision's matte, a pixel this dark (to LO) is cloth,
                               # not screen, whatever its lead. The key there runs 94-163, a dark green knit 50-81,
                               # whose lead (17-25 of the key's 58) left its edge outside CORE_PX see-through
CORE_PX = 25                  # this far inside Vision's matte, whatever isn't nearly the key is the anchor's (green
CLOTH_REL = 0.7               # clothes), so the key's soft ramp only shapes the outline, not the clothes inside it
EDGE_R, EDGE_EPS = 3, 1e-4     # guided filter that snaps the key's edge to the picture (the camera's 4:2:0 chroma
                               # leaves a blocky, speckled edge in curly hair otherwise)
PAIR_WIDTH = 0.62       # a blob this wide is two anchors touching: one spans up to 0.53, two 0.72 or more (12-04 to 12-11-2026)
PERSON_SHARE = 0.02            # of the frame: a non-key blob at least this big is a person
TOP_MARGIN = 0.005             # of the height: a blob reaching higher than this is studio clutter, not a seated anchor
NEAR_PX = 31                   # how far past Vision's matte the key may still find hair and edges
ATTACH_PX = 181              # a non-key part joined to an anchor is theirs this far past Vision's matte: Vision leaves
                             # out a Santa hat's tail and pom-pom (12-02-2026), which the key alone sees plainly
ROI_PAD = 96                 # px the render's work box reaches past Vision's matte on a green frame (ATTACH_PX's reach)
INNER_PX = 61                 # this deep inside Vision's matte the anchor stays, even in green clothes (Vision's
                               # edge can run 15-20 px loose, so shallower would keep a halo of key)


def lead(f):
    """Per pixel, 8-bit: how far green rises above the brighter of red and blue (0 where green is too dark to be
    the key)."""
    f = f.astype(np.int16)
    out = f[..., 1] - np.maximum(f[..., 0], f[..., 2])
    return np.where(f[..., 1] >= GREEN_MIN, np.maximum(out, 0), 0).astype(np.float32)


def greenness(f):
    """0..1 per pixel: lead() relative to a well-lit key."""
    return np.clip(lead(f) / GREEN_LEAD, 0, 1)


def shadow(f, vis=None):
    """0..1 per pixel: how surely a pixel too dark for lead() is the key in shadow (the arms' and hands' contact
    shadow on the green tablecloth), from its hue: green well above red and blue, however dark. On the same scale
    as green_alpha's lead over the key's own (1: key). Read per pixel (a thin shadow line) and over a SHADOW_BLUR box
    (this dark, per-pixel noise left the sleeves' fading shadow as a ragged fringe); the surer of the two counts.
    With Vision's matte `vis`, only the rows below SHADOW_FROM of the anchor's height can be shadow."""
    out = np.maximum(_shadow(f), _shadow(cv2.blur(f, (SHADOW_BLUR, SHADOW_BLUR))))
    rows = np.flatnonzero((vis > 0.25).any(axis=1)) if vis is not None else []
    if len(rows):
        out[:int(rows[0] + SHADOW_FROM * (rows[-1] - rows[0]))] = 0
    return out


def _shadow(f):
    f = f.astype(np.float32)
    rb = np.maximum(f[..., 0], f[..., 2])
    hue = f[..., 1] / np.maximum(rb, 1.0)
    lo, hi = SHADOW_HUE
    dark = (f[..., 1] - rb >= SHADOW_LEAD) & (f[..., 1] <= SHADOW_MAX_G)
    return np.where(dark, np.clip((hue - lo) / (hi - lo), 0, 1), 0).astype(np.float32)


def key_lead(f):
    """The lead of this frame's own key (its key pixels' median): the screen's lighting varies from studio to
    studio and shot to shot, so the soft-edge ramp is measured against it."""
    ld = lead(f)
    k = ld[ld > KEY_MIN * GREEN_LEAD]
    return float(np.median(k)) if k.size else float(GREEN_LEAD)


def key_mask(f):
    return greenness(f) > KEY_MIN


def green_share(f, mask=None):
    """Share of the frame that is key, or of the pixels `mask` leaves out (the background around the anchors)."""
    k = key_mask(f)
    if mask is not None:
        k = k[~mask]
    return float(k.mean()) if k.size else 0.0


def is_green(f, mask=None):
    return green_share(f, mask) >= GREEN_SHARE


def is_green_take(frames, masks=None):
    """Whether a take's sampled frames are a green screen: the median frame's background is (so one flash or a
    frame full of anchor doesn't decide)."""
    if not frames:
        return False
    masks = masks if masks is not None else [None] * len(frames)
    return float(np.median([green_share(f, m) for f, m in zip(frames, masks)])) >= GREEN_SHARE


def people(f):
    """Centre x (0..1 of the width) of each person-sized blob that isn't key, left to right. Two anchors who touch
    make one wide blob, which counts as both. A blob reaching the
    top of the frame is clutter beside the green screen (a light, a flat), never a seated anchor with headroom."""
    h, w = f.shape[:2]
    solid = (~key_mask(f)).astype(np.uint8)
    k = max(3, (w // 160) | 1)
    solid = cv2.morphologyEx(solid, cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
    n, _, stats, cents = cv2.connectedComponentsWithStats(solid, connectivity=8)
    out = []
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= PERSON_SHARE * h * w and stats[i, cv2.CC_STAT_TOP] > TOP_MARGIN * h:
            x, wide = float(cents[i][0]) / w, stats[i, cv2.CC_STAT_WIDTH] / w
            out += [x - wide / 4, x + wide / 4] if wide > PAIR_WIDTH else [x]
    return sorted(out)


def green_camera(f):
    """M, L or R for a green-screen frame, from its people; None when nobody is in it."""
    xs = people(f)
    if len(xs) >= 2:
        return "M"
    if len(xs) == 1:
        return "L" if xs[0] > 0.5 else "R"
    return None


def attached(rel, vis):
    """0/1: what isn't plainly key (rel under KEY_HI) and touches an anchor's solid core (Vision's matte over 0.5),
    within ATTACH_PX of it: a hat's tail, a pom-pom, a held prop. Clutter beside the screen doesn't touch anyone."""
    solid = (rel < KEY_HI).astype(np.uint8)
    _, labels = cv2.connectedComponents(solid, connectivity=8)
    ids = np.unique(labels[(vis > 0.5) & (solid > 0)])
    reach = cv2.dilate((vis > 0.25).astype(np.uint8), np.ones((ATTACH_PX, ATTACH_PX), np.uint8))
    return (np.isin(labels, ids[ids > 0]) & (reach > 0)).astype(np.uint8)


def dark_cloth(frame, rel):
    """0..1 per pixel: how far darker than the key it is (1 at DARK_CLOTH's LO share of the key's green and under).
    The key's green is read from this picture's plain key (rel over KEY_HI)."""
    g = frame[..., 1].astype(np.float32)
    k = g[rel > KEY_HI]
    if k.size < 100:
        return np.zeros_like(g)
    lo, hi = DARK_CLOTH[0] * float(np.median(k)), DARK_CLOTH[1] * float(np.median(k))
    return 1 - np.clip((g - lo) / (hi - lo), 0, 1)


def green_alpha(frame, vis, key=None, clothes=True):
    """Anchor alpha (0..1) on a green-screen frame. The key decides the edge (hair, fingers, soft focus); Vision's
    matte `vis` (0..1) decides who is kept (anchors, not crew or clutter beside the screen), and deep inside it the
    anchor stays where the key would eat dark green clothes, but not where the picture is plainly the key (between
    the arms, the tablecloth). The edge is then snapped to the picture. `key` is the take's key_lead (else this
    frame's); `clothes` is whether anyone wears green (wears_green): when nobody does, dark green inside an anchor is
    the key in shadow (between an arm and the body), not cloth."""
    rel = lead(frame) / max(1.0, key if key is not None else key_lead(frame))
    if clothes:
        rel = rel * (1 - dark_cloth(frame, rel) * ((vis > 0.5) & (rel < KEY_HI)))
    rel = np.maximum(rel, shadow(frame, vis))
    a_key = 1 - np.clip((rel - KEY_LO) / (KEY_HI - KEY_LO), 0, 1)
    near = np.maximum(cv2.dilate((vis > 0.25).astype(np.uint8), np.ones((NEAR_PX, NEAR_PX), np.uint8)),
                      attached(rel, vis))
    near = cv2.GaussianBlur(near.astype(np.float32), (15, 15), 0)
    inner = cv2.GaussianBlur(cv2.erode((vis > 0.5).astype(np.uint8), np.ones((INNER_PX, INNER_PX), np.uint8))
                             .astype(np.float32), (9, 9), 0) * (rel < PROTECT)
    core = cv2.GaussianBlur(cv2.erode((vis > 0.5).astype(np.uint8), np.ones((CORE_PX, CORE_PX), np.uint8))
                            .astype(np.float32), (9, 9), 0) * (rel < CLOTH_REL)
    a = np.clip(np.maximum(a_key * near, np.maximum(inner, core)), 0, 1).astype(np.float32)
    return np.clip(guided(frame, a, r=EDGE_R, eps=EDGE_EPS), 0, 1).astype(np.float32)


GREEN_CLOTHES = 0.03           # share of the solid anchors from which somebody is wearing green
RIM_PX = 81                    # how far in from an anchor's outline green is spill when nobody wears green
PATCH_PX = 31                  # ...and how thick a green patch has to be to be somebody's
CLOTH_CHROMA = (0.32, 0.4)     # green's rise over red and blue's mean, per unit of brightness: spill on a white shirt
CLOTH_LUMA = (30, 45)          # or skin is under 0.3, a green knit 0.43 to 0.87 (12-11-2026); and clothes are
                               # brighter than spill-lit dark hair


def cloth_green(frame):
    """0..1 per pixel: far greener than spill makes anything, and not dark: clothes that are green themselves."""
    f = frame.astype(np.float32)
    luma = f.mean(axis=2)
    chroma = (f[..., 1] - (f[..., 0] + f[..., 2]) / 2) / np.maximum(luma, 1.0)
    return (np.clip((chroma - CLOTH_CHROMA[0]) / (CLOTH_CHROMA[1] - CLOTH_CHROMA[0]), 0, 1)
            * np.clip((luma - CLOTH_LUMA[0]) / (CLOTH_LUMA[1] - CLOTH_LUMA[0]), 0, 1))


def wears_green(frames, alphas):
    """Whether an anchor in these frames wears green: enough of the solid anchors is cloth_green. Spill on hands and
    sleeves is at most 1.1% of them, a green sweater on one of two anchors 5.5% (12-04 to 12-11-2026)."""
    shares = [float(((cloth_green(f) > 0.5) & (a >= 0.98)).sum()) / max(1, int((a >= 0.98).sum()))
              for f, a in zip(frames, alphas)]
    return bool(shares) and float(np.median(shares)) >= GREEN_CLOTHES


def despill(frame, a, clothes=True):
    """The frame with green spill pulled out of the whole anchor: green no higher than the average of red and blue
    (the brighter of them would leave a teal edge on a navy shirt). The green screen and tablecloth bounce light onto
    hands, forearms and the underside of hair, not just the edge. Skin, hair, greys and dark clothes (green at or
    below that average) are untouched. Clothes that are green themselves (far greener than spill makes anything, and
    not dark) keep their colour inside the anchor; at its soft edge they're despilled like the rest. When nobody
    wears green (`clothes`), only a patch well inside the anchor keeps it (a logo on a shirt): green at the rim of a
    hand or sleeve is the tablecloth's light, and a thin sliver is the screen seen between an arm and the body."""
    out = frame.copy()
    f = frame.astype(np.float32)
    g, rb = f[..., 1], (f[..., 0] + f[..., 2]) / 2
    solid, green = (a >= 0.98).astype(np.uint8), cloth_green(frame).astype(np.float32)
    if not clothes:
        solid = cv2.erode(solid, np.ones((RIM_PX, RIM_PX), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=1)
        green = cv2.morphologyEx(green, cv2.MORPH_OPEN, np.ones((PATCH_PX, PATCH_PX), np.uint8))
    keep = cv2.GaussianBlur(green, (5, 5), 0) * solid
    pulled = np.minimum(g, np.floor(rb))
    out[..., 1] = np.where(a > 0.01, np.round(pulled + keep * (g - pulled)), g).astype(out.dtype)
    return out
