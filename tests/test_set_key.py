"""An anchor moved off the set they were filmed on, against pictures whose right answer is known."""
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / ".claude/skills/infocus-show/scripts"))
sys.path.insert(0, str(Path(__file__).parent))
import anchor_alpha  # noqa: E402
import set_key  # noqa: E402
from test_green_key import camera  # noqa: E402
from test_green_screen import H, W  # noqa: E402

SKY = np.float32([85, 150, 185])
NIGHT = np.float32([25, 25, 60])
HAIR = np.float32([85, 62, 45])
UP = np.clip((700 - np.arange(H, dtype=np.float32)) / 80, 0, 1)[:, None]


def filmed(thin=0.0):
    """(frame, Vision's matte, the set behind, true alpha): a head of brown hair keyed over the sky, with a patch at
    the temple the switcher keyed `thin` see-through."""
    a = np.zeros((H, W), np.float32)
    cv2.ellipse(a, (960, 420), (170, 220), 0, 0, 360, 1, -1)
    a = cv2.GaussianBlur(a, (0, 0), 1.5)
    keyed = a.copy()
    keyed[360:460, 1040:1110] *= 1 - thin
    back = np.zeros((H, W, 3), np.float32) + SKY
    frame = camera(HAIR * keyed[..., None] + back * (1 - keyed[..., None]))
    return frame, cv2.GaussianBlur((a > 0.5).astype(np.float32), (0, 0), 4), back.astype(np.uint8), a


def moved(frame, vis, back):
    matte = anchor_alpha.alpha_for(frame, vis, back, "M", 600)
    old = anchor_alpha.unmix(frame, matte, back) * matte[..., None]
    hair, thin, w, at = set_key.cut_out(frame, matte, vis, back, UP)
    was = old + NIGHT * (1 - matte[..., None])
    share, alpha = old.copy(), matte.copy()
    share[at] += (hair - share[at]) * w[..., None]
    alpha[at] += (thin - alpha[at]) * w
    return was, share + NIGHT * (1 - alpha[..., None])


def test_no_line_of_the_old_sky_is_left_round_hair():
    # 10-30-2026: a cyan line round every head once the show was moved to the Halloween set
    frame, vis, back, a = filmed()
    was, now = moved(frame, vis, back)
    truth = HAIR * a[..., None] + NIGHT * (1 - a[..., None])
    band = cv2.dilate(((a > 0.02) & (a < 0.98)).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    band[640:] = False
    assert np.abs(now - truth)[band].mean() < 6
    assert np.abs(now - truth)[band].mean() < 0.5 * np.abs(was - truth)[band].mean()


def test_hair_the_switcher_keyed_half_away_gets_its_colour_back():
    frame, vis, back, _ = filmed(thin=0.45)
    was, now = moved(frame, vis, back)
    patch = (slice(380, 440), slice(1060, 1090))
    assert np.abs(was[patch] - HAIR).mean() > 30
    assert np.abs(now[patch] - HAIR).mean() < 12


def test_nothing_changes_where_the_set_behind_is_not_the_sky():
    frame, vis, _, _ = filmed()
    wall = np.full((H, W, 3), (190, 170, 150), np.uint8)
    assert set_key.cut_out(frame, vis, vis, wall, UP) is None


def test_skin_the_colour_of_the_desks_trim_leaves_no_hole_in_a_hand():
    # 10-30-2026: the hand lost ragged bits where its skin matched the light trim of the desk behind it
    plate = np.full((H, W, 3), (70, 66, 64), np.uint8)
    plate[900:914] = (205, 160, 140)
    frame = plate.copy()
    frame[800:930, 800:1000] = (205, 160, 140)
    vis = np.zeros((H, W), np.float32)
    vis[800:930, 800:1000] = 1
    a = anchor_alpha.alpha_for(frame, vis, plate, "M", 400)
    assert a[902:912, 806:994].min() > 0.9
    assert a[905, 700] < 0.05
