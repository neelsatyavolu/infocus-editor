"""The anchors' alpha on one frame of a recording whose virtual set is baked in.

Vision person instances (anchor_matte) decide what is anchor, hands and fingers too, whose skin can match the set's
wood exactly. The set plate (the package PNG the switcher keyed onto, pixel for pixel) only takes pixels away: near
Vision's loose edge, a pixel within compression noise of the set is set. Raw green-screen feeds are keyed instead
(green_screen.py).
"""
import cv2
import numpy as np

from common import SCREENS

H, W = 1080, 1920
CARD_INK = (15, 17, 15)                       # announcement card background (#0F110F)
BOX_PAD = 30                                  # old plates can sit a little outside their analysis zone
GAP_PX = 25                                   # gaps in the anchor up to this wide are the set's colour, not the set
ROI_PAD = 48                                  # px around Vision's matte where the anchor's edge and hair can reach


def texture(plate):
    """Local contrast of the set image (0-255), where compression error runs high. The renderer works it out once
    per take and passes it in."""
    g = cv2.cvtColor(plate, cv2.COLOR_RGB2GRAY)
    k = np.ones((5, 5), np.uint8)
    return cv2.GaussianBlur((cv2.dilate(g, k) - cv2.erode(g, k)).astype(np.float32), (0, 0), 3)


def guided(frame, p, r=8, eps=1e-3):
    """Guided filter: snaps Vision's soft, low-res matte to the picture's own edges."""
    i = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    box = lambda x: cv2.boxFilter(x, -1, (2 * r + 1, 2 * r + 1))  # noqa: E731
    mi, mp = box(i), box(p)
    a = (box(i * p) - mi * mp) / (box(i * i) - mi * mi + eps)
    return np.clip(box(a) * i + box(mp - a * mi), 0, 1)


def roi(vis, pad=ROI_PAD):
    """(y0, y1, x0, x1): the box around Vision's matte, padded, where all the per-frame work happens; None when the
    matte is empty."""
    ys = np.nonzero(vis.max(1) > 0.02)[0]
    if not len(ys):
        return None
    xs = np.nonzero(vis.max(0) > 0.02)[0]
    h, w = vis.shape
    return max(0, ys[0] - pad), min(h, ys[-1] + 1 + pad), max(0, xs[0] - pad), min(w, xs[-1] + 1 + pad)


def alpha_for(frame, vis, plate, cam, chin, origin=(0, 0), tex=None):
    """Anchor alpha (0..1). `vis` is Vision's matte (0..1), `plate` the set the frame was keyed onto, `chin` the row
    under the anchors' faces: hair above it, shoulders, arms and clothes below. The images may be a crop of the
    frame whose top-left is at `origin` (row, col), with `tex` the same crop of texture(full plate). With no plate
    (a set the package doesn't have) it is Vision's matte alone, snapped to the picture's edges."""
    if plate is None:
        return cv2.GaussianBlur(np.clip((guided(frame, vis) - 0.35) / 0.3, 0, 1), (3, 3), 0)
    d = cv2.medianBlur(np.clip(np.abs(frame.astype(np.int16) - plate.astype(np.int16)).max(2), 0, 255)
                       .astype(np.uint8), 3).astype(np.float32)
    # The recording is low-bitrate H.264, so fine set detail (the wall slats, edges) is off by more than flat areas:
    # what counts as "the same as the set" widens with the plate's local texture.
    tex = texture(plate) if tex is None else tex
    oy, ox = origin
    hh, ww = vis.shape
    person = np.clip((guided(frame, vis) - 0.35) / 0.3, 0, 1)
    differs = np.clip((d - 4 - 0.3 * tex) / 8, 0, 1)
    # Skin the colour of the desk's trim is not a hole in a hand: small gaps in what differs are filled, where Vision
    # sees the anchor (10-30-2026).
    differs = np.maximum(differs, cv2.morphologyEx(differs, cv2.MORPH_CLOSE, cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (GAP_PX, GAP_PX))) * (vis > 0.5))
    inner = cv2.GaussianBlur(cv2.erode((vis > 0.5).astype(np.uint8), np.ones((25, 25), np.uint8))
                             .astype(np.float32), (9, 9), 0)        # deep inside, a shirt may match the set: keep
    a = person * np.maximum(inner, differs)
    # Vision sometimes leaves a hole the body surrounds (a shirt print on some frames): there the set decides,
    # so a print that differs from the set comes back and a real gap between an arm and the body stays open.
    holes = cv2.GaussianBlur(enclosed(vis > 0.5).astype(np.float32), (5, 5), 0)
    a = np.maximum(a, holes * differs)
    up = np.clip((chin + 80 - np.arange(oy, oy + hh, dtype=np.float32)) / 80, 0, 1)[:, None]
    # Hair is see-through at its edge and can reach past Vision's: the gentle plate difference adds it back.
    near = cv2.GaussianBlur(cv2.dilate((vis > 0.25).astype(np.uint8), np.ones((13, 13), np.uint8))
                            .astype(np.float32), (15, 15), 0)
    hair = np.clip((d - 6 - 0.3 * tex) / 18, 0, 1) * near * up
    # Skin and clothes have hard edges with a thin fringe of the switcher's key spill (invisible where it was keyed,
    # plain once moved): below the chin the edge is choked 2 px.
    a = np.maximum(a * up + cv2.erode(a, np.ones((5, 5), np.uint8)) * (1 - up), hair)
    if cam in SCREENS:                                               # the TV holds a card, not the plate's blue
        x, y, w, h = SCREENS[cam]
        ty0, ty1 = max(0, y - oy), min(hh, y + h - oy)
        tx0, tx1 = max(0, x - ox), min(ww, x + w - ox)
        if ty0 < ty1 and tx0 < tx1:
            tv = (slice(ty0, ty1), slice(tx0, tx1))
            bright = np.clip((frame[tv].max(2).astype(np.float32) - 30) / 22, 0, 1)
            a[tv] = np.maximum(inner[tv], person[tv] * bright)
    return cv2.GaussianBlur(a, (3, 3), 0)


def enclosed(mask):
    """Pixels outside `mask` that it surrounds: not reachable from the image border without crossing it."""
    outside = np.pad((~mask).astype(np.uint8), 1, constant_values=1)
    reach = np.zeros((outside.shape[0] + 2, outside.shape[1] + 2), np.uint8)
    cv2.floodFill(outside, reach, (0, 0), 2)
    return outside[1:-1, 1:-1] == 1


POSE_MIN = 0.3                                # Vision joint confidence a limb is drawn from


def arm_mask(people, shape, origin=(0, 0)):
    """Where the anchors' arms and hands are (0..1), from Vision body pose ({"ls", "le", "lw", "rs", "re", "rw":
    [x, y, confidence]} per person, frame pixels): a capsule from each shoulder to elbow to wrist, and on past the
    wrist for the hand, as thick as the person's shoulders are wide suggests. `shape` and `origin` (row, col) place
    it in a crop of the frame."""
    h, w = shape
    m = np.zeros((h, w), np.uint8)
    oy, ox = origin
    for p in people:
        def pt(key):
            j = p.get(key)
            return np.array(j[:2], np.float32) - (ox, oy) if j and j[2] >= POSE_MIN else None
        ls, rs = pt("ls"), pt("rs")
        width = float(np.linalg.norm(ls - rs)) if ls is not None and rs is not None else 200.0
        t = max(30.0, 0.32 * width)
        if not any(pt(side + "e") is not None and pt(side + "w") is not None for side in "lr"):
            # No forearm seen (a camera framed too tight): nothing of this anchor can be told apart, so keep them.
            xs = [j[0] for j in (ls, rs) if j is not None]
            if xs:
                m[:, max(0, int(min(xs) - width)):max(0, int(max(xs) + width))] = 1
            continue
        for side in "lr":
            s, e, wr = pt(side + "s"), pt(side + "e"), pt(side + "w")
            limbs = [(s, e, 1.1 * t), (e, wr, t)]
            if e is not None and wr is not None:
                limbs.append((wr, wr + 0.55 * (wr - e), 1.5 * t))      # the hand, past the wrist
            for a, b, thick in limbs:
                if a is not None and b is not None:
                    cv2.line(m, tuple(int(v) for v in a), tuple(int(v) for v in b), 1, int(thick), cv2.LINE_AA)
                    cv2.circle(m, tuple(int(v) for v in b), int(thick / 2), 1, -1)
    return cv2.GaussianBlur(m.astype(np.float32), (9, 9), 0)


def behind_table(a, arms, edge_rows):
    """The alpha with the table top in front: below the table's back edge (`edge_rows`, one row per column of `a`)
    only the arms and hands stay; the body goes behind the table. Without a pose (`arms` None) nothing is hidden."""
    if arms is None:
        return a
    below = np.arange(a.shape[0], dtype=np.float32)[:, None] > edge_rows[None, :]
    return np.where(below, a * arms, a)


def cut_boxes(a, boxes, pad=BOX_PAD):
    """The alpha with nothing inside each old graphic's box (x0, y0, x1, y1), padded: a plate the switcher burned
    in over the anchor stays where it was instead of moving with them (the fresh cover goes on top)."""
    out = a.copy()
    for x0, y0, x1, y1 in boxes:
        out[max(0, y0 - pad):max(0, y1 + pad), max(0, x0 - pad):max(0, x1 + pad)] = 0
    return out


def patch_mask(frame, clean, boxes, feather=8, only_graphic=False):
    """Where (0..1) `frame` should take `clean`, a frame of the same take without the old graphic: each box
    (x0, y0, x1, y1), feathered just outside so there's no seam. With only_graphic, just the pixels in the boxes that
    changed from the clean frame and look like a package graphic (dark plate, accent colour, white text), grown a
    little: an arm or hand that moved since the clean frame stays live."""
    h, w = frame.shape[:2]
    m = np.zeros((h, w), np.uint8)
    for x0, y0, x1, y1 in boxes:
        m[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = 1
    if only_graphic:
        from analyze import brand_mask
        changed = np.abs(frame.astype(np.int16) - clean.astype(np.int16)).max(2) > 40
        looks = (frame.max(2) < 45) | brand_mask(frame) | (frame.min(2) > 200)
        m = m & (changed & looks).astype(np.uint8)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))       # the text inside the plate
    m = cv2.dilate(m, np.ones((2 * feather + 1, 2 * feather + 1), np.uint8))
    return cv2.blur(m.astype(np.float32), (2 * feather + 1, 2 * feather + 1))


def blend(a, b, m):
    """a where m is 0, b where it is 1 (images or mattes)."""
    m = m[..., None] if a.ndim == 3 else m
    return a.astype(np.float32) * (1 - m) + b.astype(np.float32) * m


def patch(frame, clean, boxes, feather=8, only_graphic=False):
    """`frame` with the old graphic's boxes taken from `clean` (see patch_mask)."""
    return blend(frame, clean, patch_mask(frame, clean, boxes, feather, only_graphic))


def cut_and_measure(a, boxes):
    """(alpha with the old graphics cut out, anchor area in px). The area is the whole anchor's, so cutting an old
    plate out never reads as the matte jumping."""
    area = int((a > 0.5).sum())
    return (cut_boxes(a, boxes) if boxes else a), area


def unmix(frame, a, behind):
    """Foreground colour with the old set colour taken out of semi-transparent edge pixels: C = aF + (1-a)B."""
    f = frame.astype(np.float32)
    at = np.nonzero((a > 0.05) & (a < 0.98))                    # a few percent of the picture
    aa = a[at][:, None]
    f[at] = np.clip((f[at] - (1 - aa) * behind[at].astype(np.float32)) / aa, 0, 255)
    return f


def median3(a, b, c):
    return np.maximum(np.minimum(a, b), np.minimum(np.maximum(a, b), c))


def steady(mattes):
    """Median of each matte with its neighbours in time: Vision's edge shimmer goes, real movement stays."""
    prev = cur = None
    for nxt in mattes:
        if cur is not None:
            yield median3(prev, cur, nxt)
        prev, cur = (cur if cur is not None else nxt), nxt
    if cur is not None:
        yield median3(prev, cur, cur)
