"""The green-screen cut-out against pictures whose right answer is known: an anchor's colour laid over a lit screen
through a soft outline, with the camera's half-resolution colour and noise."""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / ".claude/skills/infocus-show/scripts"))
sys.path.insert(0, str(Path(__file__).parent))
import green_key  # noqa: E402
from test_green_screen import H, W, SWEATER_DARK, green_frame, sweater_frame  # noqa: E402

SCREEN = np.float32([45, 155, 85])
NEW_SET = np.float32([32, 66, 130])


def camera(img, noise=2.0, seed=1):
    """What the camera records: noise, and colour at half the resolution."""
    rng = np.random.default_rng(seed)
    y = cv2.cvtColor(np.clip(img + rng.normal(0, noise, img.shape), 0, 255).astype(np.uint8), cv2.COLOR_RGB2YCrCb)
    for c in (1, 2):
        half = cv2.resize(y[..., c], (W // 2, H // 2), interpolation=cv2.INTER_AREA)
        y[..., c] = cv2.resize(half, (W, H), interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(y, cv2.COLOR_YCrCb2RGB)


def scene(color, hairs=80):
    """(camera frame, Vision's matte, the anchor's colour, the true alpha)."""
    rng = np.random.default_rng(2)
    a = np.zeros((H, W), np.float32)
    cv2.ellipse(a, (960, 420), (170, 220), 0, 0, 360, 1, -1)
    cv2.rectangle(a, (640, 640), (1280, 1000), 1, -1)
    for _ in range(hairs):
        t = rng.uniform(np.pi, 2 * np.pi)
        p = np.array([960 + 165 * np.cos(t), 420 + 215 * np.sin(t)])
        q = p + rng.uniform(15, 45) * np.array([np.cos(t), np.sin(t)])
        cv2.line(a, tuple(int(v) for v in p), tuple(int(v) for v in q), 1, 1, cv2.LINE_AA)
    a = cv2.GaussianBlur(a, (0, 0), 1)
    lit = SCREEN * np.linspace(0.8, 1.1, W, dtype=np.float32)[None, :, None]   # brighter on one side
    anchor = np.zeros((H, W, 3), np.float32) + np.float32(color)
    vis = cv2.GaussianBlur((a > 0.6).astype(np.float32), (0, 0), 4)
    return camera(anchor * a[..., None] + lit * (1 - a[..., None])), vis, anchor, a


def over(fg, a, back=NEW_SET):
    return fg + back * (1 - a[..., None])


@pytest.mark.parametrize("name,color,most", [
    ("red hat", (200, 35, 35), 6), ("white fur", (225, 225, 228), 5), ("black hair", (28, 22, 20), 4.5),
    ("brown hair", (90, 62, 45), 4.5), ("skin", (205, 150, 125), 5), ("denim", (60, 90, 140), 4)])
def test_an_edge_over_a_new_set_looks_as_if_it_was_filmed_there(name, color, most):
    # 12-04 and 12-09-2026: green left in the edge pixels drew a brown line round red hats, a pale one round white fur
    frame, vis, anchor, a = scene(color)
    fg, got = green_key.cut_out(frame, vis, clothes=False)
    band = cv2.dilate(((a > 0.02) & (a < 0.98)).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    band[600:] = False
    truth = over(anchor * a[..., None], a)
    assert np.abs(over(fg, got) - truth)[band].mean() < most
    assert np.abs(got - a)[band].mean() < 0.06
    empty = cv2.dilate((a > 0).astype(np.uint8), np.ones((9, 9), np.uint8)) == 0
    assert got[a > 0.999].min() > 0.95 and np.percentile(got[empty], 99.99) < 0.05


def test_a_hands_shadow_darkens_the_new_table_and_leaves_no_ragged_bits():
    # 12-09-2026: the shadow under a hand was cut out in pieces, some of it left as pale gaps or dark scraps
    f = green_frame([0.5]).astype(np.float32)
    shade = np.ones((H, W), np.float32)
    cv2.ellipse(shade, (960, 930), (330, 60), 0, 0, 360, 0.5, -1)
    f *= cv2.GaussianBlur(shade, (0, 0), 12)[..., None]
    f[700:930, 768:1152] = (190, 140, 120)                      # the hands, resting on the table
    vis = np.zeros((H, W), np.float32)
    vis[int(0.25 * H):930, 768:1152] = 1
    fg, a = green_key.cut_out(camera(f), vis, clothes=False)
    seen = over(fg, a, np.float32([90, 85, 84])).mean(axis=2)
    under = seen[950:965, 850:1070]
    assert 40 < under.mean() < 75 and under.std() < 6           # darker than the table (86), but no hole
    assert seen[1040:1070, 300:500].mean() == pytest.approx(86, abs=3)
    assert a[800, 960] > 0.98


def test_a_green_sweater_is_kept_whole_and_green():
    f, vis = sweater_frame()
    fg, a = green_key.cut_out(f, vis, clothes=True)
    inside = (slice(int(0.5 * H), 1000), slice(790, 1130))
    assert a[inside].min() > 0.9
    dark = (f == SWEATER_DARK).all(axis=2)[inside]
    assert np.abs(fg[inside][dark] - np.float32(SWEATER_DARK)).mean() < 6
    assert a[800, 760] < 0.1


def test_spill_is_pulled_out_when_nobody_wears_green():
    f = green_frame([0.5])
    f[600:1000, 768:1152] = (150, 190, 140)                     # a white shirt lit green
    vis = np.zeros((H, W), np.float32)
    vis[int(0.25 * H):, 768:1152] = 1
    fg, a = green_key.cut_out(f, vis, clothes=False)
    assert fg[800, 960, 1] <= 146 and a[800, 960] > 0.98


def test_a_logo_stays_green_and_light_on_a_hand_does_not_when_nobody_wears_green():
    # 12-09-2026: the rule that keeps green clothes green also kept the tablecloth's light on a hand
    f = green_frame([0.5])
    f[500:1000, 768:1152] = 190
    green = (45, 120, 60)
    f[985:1000, 900:1000] = green                               # the tablecloth's light on the rim
    f[700:750, 920:1000] = green                                # a logo
    vis = np.zeros((H, W), np.float32)
    vis[int(0.25 * H):1000, 768:1152] = 1
    fg, a = green_key.cut_out(f, vis, clothes=False)
    assert fg[725, 960, 1] > 110 and a[725, 960] > 0.98
    assert fg[992, 950, 1] <= 54


def test_tablecloth_inside_visions_matte_at_the_frames_edge_is_not_a_logo():
    # 12-09-2026, scholarships: a strip of cloth under the wrist, cut off by the bottom of the frame, stayed green
    f = green_frame([0.5])
    f[int(0.45 * H):1020, 600:1320] = (190, 150, 130)
    vis = np.zeros((H, W), np.float32)
    vis[int(0.25 * H):int(0.45 * H), 912:1008] = 1
    vis[int(0.45 * H):, 600:1320] = 1
    fg, a = green_key.cut_out(f, vis, clothes=False)
    strip = fg[1030:, 700:1220]
    assert (strip[..., 1] - np.maximum(strip[..., 0], strip[..., 2])).max() < 5


def test_a_hat_tail_vision_leaves_out_is_kept_and_clutter_is_not():
    f = green_frame([0.5])
    f[180:300, 820:900] = (200, 40, 40)
    f[180:270, 900:1000] = (200, 40, 40)
    f[300:700, 100:220] = (90, 90, 90)                          # a light stand, touching nobody
    vis = np.zeros((H, W), np.float32)
    vis[int(0.25 * H):, 768:1152] = 1
    vis[200:int(0.25 * H), 912:1008] = 1
    _, a = green_key.cut_out(f, vis, clothes=False)
    assert a[200, 840] > 0.9 and a[500, 160] < 0.05


def test_a_frame_with_no_plain_screen_or_nobody_in_it_still_comes_back():
    f = np.full((200, 300, 3), 120, np.uint8)
    fg, a = green_key.cut_out(f, np.ones((200, 300), np.float32), key=70, clothes=False)
    assert np.isfinite(fg).all() and a[100, 150] > 0.98
    fg, a = green_key.cut_out(f, np.zeros((200, 300), np.float32), key=70, clothes=False)
    assert np.isfinite(fg).all() and a.max() == 0


def test_a_sliver_of_a_picture_is_no_trouble():
    for shape in ((6, 200), (200, 6), (5, 5)):
        frame = np.zeros((*shape, 3), np.uint8) + np.uint8([40, 180, 60])
        vis = np.zeros(shape, np.float32)
        vis[:2, :2] = 1
        share, alpha = green_key.cut_out(frame, vis, 130, False)
        assert np.isfinite(share).all() and alpha.shape == shape


def test_nothing_in_the_keyer_turns_64_bit():
    """Twice the memory for every step made a green-screen show's re-compositing 60% slower on the studio Mac."""
    frame, vis = green_frame([0.5]), np.zeros((H, W), np.float32)
    vis[300:, 800:1100] = 1
    wide = set()

    def look(call, event, _):
        if event == "return" and call.f_code.co_filename.endswith("green_key.py"):
            wide.update(f"{call.f_code.co_name}.{n}" for n, x in call.f_locals.items()
                        if isinstance(x, np.ndarray) and x.dtype == np.float64 and x.size > 10_000)
        return look
    sys.settrace(look)
    try:
        for clothes in (False, True):
            green_key.cut_out(frame, vis, np.float64(130), clothes)
    finally:
        sys.settrace(None)
    assert not wide
