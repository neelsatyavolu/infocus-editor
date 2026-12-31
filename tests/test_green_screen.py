"""Raw green-screen camera feeds: telling them from baked-set frames, which camera they are, the chroma-key alpha and
the spill. Synthetic frames only (no real green-screen sample yet)."""
import sys
from pathlib import Path

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"
sys.path.insert(0, str(SCRIPTS))

import green_screen  # noqa: E402

H, W = 1080, 1920
KEY = (40, 175, 70)
SHIRT = (60, 70, 140)


def green_frame(people_x=(), rng_seed=0, h=H, w=W):
    """A lit green screen with a seated 'anchor' (a head over a torso running off the bottom) at each centre x."""
    rng = np.random.default_rng(rng_seed)
    f = np.clip(np.array(KEY, np.float32) + rng.normal(0, 4, (h, w, 3)), 0, 255).astype(np.uint8)
    for cx in people_x:
        x = int(cx * w)
        f[int(0.25 * h):int(0.45 * h), x - w // 40:x + w // 40] = (190, 150, 130)          # face
        f[int(0.45 * h):, x - w // 10:x + w // 10] = SHIRT                                   # body
    return f


def test_green_frames_are_told_from_the_sets():
    assert green_screen.is_green(green_frame([0.3, 0.7]))
    rng = np.random.default_rng(2)
    set_like = np.clip(rng.normal((110, 95, 80), 20, (H, W, 3)), 0, 255).astype(np.uint8)   # warm studio set
    assert not green_screen.is_green(set_like)
    dark_green = np.full((H, W, 3), (20, 45, 25), np.uint8)                                  # a dark green wall
    assert not green_screen.is_green(dark_green)


def test_take_needs_most_sampled_frames_green():
    g, s = green_frame([0.5]), np.full((H, W, 3), 120, np.uint8)
    assert green_screen.is_green_take([g, g, s])
    assert not green_screen.is_green_take([g, s, s])
    assert not green_screen.is_green_take([])


def test_background_share_ignores_the_anchors():
    f = green_frame([0.5])
    mask = np.zeros((H, W), bool)
    mask[:, 600:1320] = True                                    # an anchor filling the middle of the frame
    f[:, 600:1320] = SHIRT
    assert green_screen.green_share(f, mask) > 0.95


def test_camera_from_where_the_people_sit():
    assert green_screen.green_camera(green_frame([0.3, 0.7])) == "M"
    assert green_screen.green_camera(green_frame([0.78])) == "L"       # TV on the left, anchor on the right
    assert green_screen.green_camera(green_frame([0.25])) == "R"
    assert green_screen.green_camera(green_frame([])) is None


def test_camera_works_at_analysis_resolution_and_ignores_clutter():
    f = green_frame([0.78], h=270, w=480)
    f[:, :30] = (90, 90, 90)                                    # a flat beside the screen, floor to ceiling
    assert green_screen.green_camera(f) == "L"


def test_alpha_keeps_the_anchor_and_drops_the_key():
    f = green_frame([0.5])
    vis = np.zeros((H, W), np.float32)
    vis[int(0.22 * H):, 748:1172] = 1                           # Vision's matte, 20 px loose
    a = green_screen.green_alpha(f, vis)
    assert a[800, 960] > 0.98 and a[350, 960] > 0.98             # body and face
    assert a[800, 1165] < 0.05 and a[800, 755] < 0.05            # key inside Vision's loose edge
    assert a[800, 300] < 0.01                                    # key far away


def test_alpha_ignores_people_vision_didnt_keep():
    f = green_frame([0.25, 0.75])
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 1240:1640] = 1                          # only the right-hand anchor is kept (e.g. L camera)
    a = green_screen.green_alpha(f, vis)
    assert a[800, 1440] > 0.98 and a[800, 480] < 0.01


def test_alpha_keeps_dark_green_clothes_deep_inside_the_anchor():
    f = green_frame([0.5])
    f[700:1000, 900:1020] = (40, 80, 45)                        # a dark green tie: green, but well short of the key
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 768:1152] = 1
    a = green_screen.green_alpha(f, vis)
    assert a[850, 960] > 0.9


def test_alpha_drops_the_key_showing_inside_vision_matte():
    f = green_frame([0.5])
    f[880:940, 900:1020] = KEY                                  # the screen between the arms and the body
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 768:1152] = 1                           # Vision fills the gap in
    a = green_screen.green_alpha(f, vis)
    assert a[910, 960] < 0.05


def test_the_arms_contact_shadow_on_the_green_table_is_keyed():
    # Measured on the 11-20-2026 show: under a forearm resting on the green tablecloth, a dark green shadow line
    # (too dark for the key's brightness floor) stayed on as a black sliver between the arm and the virtual table.
    f = green_frame([0.5])
    f[960:966, 700:1200] = (19, 39, 17)                         # the shadow line
    f[966:970, 700:1200] = (16, 62, 27)                         # shadow fading into the cloth
    f[900:960, 700:1200] = (110, 85, 60)                        # the forearm
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 650:1250] = 1                           # Vision's matte runs over the shadow
    a = green_screen.green_alpha(f, vis)
    assert a[963, 950] < 0.1 and a[968, 950] < 0.1
    assert a[930, 950] > 0.98


def test_dark_hair_and_black_clothes_with_a_little_spill_are_kept():
    f = green_frame([0.5])
    f[300:400, 900:1020] = (26, 41, 29)                         # dark hair, green spill (real sample)
    f[700:800, 900:1020] = (20, 26, 18)                         # a black hoodie
    f[800:900, 900:1020] = (43, 52, 29)                         # skin in shadow over the cloth
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 768:1152] = 1
    a = green_screen.green_alpha(f, vis)
    assert a[350, 960] > 0.98 and a[750, 960] > 0.98 and a[850, 960] > 0.98


def test_soft_edge_is_partial():
    f = green_frame([])
    f[:, 900:1000] = (0.5 * np.array(KEY) + 0.5 * np.array((200, 160, 140))).astype(np.uint8)   # half-hair, half-key
    vis = np.zeros((H, W), np.float32)
    vis[:, 940:1100] = 1                                        # the hair is at Vision's edge
    a = green_screen.green_alpha(f, vis)
    assert 0.1 < a[500, 950] < 0.9


def test_despill_pulls_green_out_of_the_whole_anchor():
    f = np.zeros((40, 40, 3), np.uint8)
    f[...] = (150, 190, 140)                                    # a white shirt with green spill
    a = np.zeros((40, 40), np.float32)
    a[:, :20] = 1
    a[:, 20] = 0.5
    out = green_screen.despill(f, a)
    assert out[20, 20, 1] == 145                                 # edge: green no higher than red and blue's mean
    assert out[20, 0, 1] == 145                                  # middle too (the tablecloth's bounce on the hands)
    assert out[20, 39, 1] == 190                                 # outside the anchor: untouched
    assert f[20, 20, 1] == 190                                   # input untouched
    skin = np.full((40, 40, 3), (200, 150, 130), np.uint8)
    assert (green_screen.despill(skin, a) == skin).all()          # red above green: nothing to pull


def test_classify_reads_green_frames_as_their_camera_only_when_asked():
    import analyze
    mid = np.full((270, 480, 3), (110, 95, 80), np.uint8)                   # stand-in for the empty Middle set
    f = green_frame([0.3, 0.7], h=270, w=480)
    assert analyze.classify(f, mid) == "GREEN"                              # in a render: raw green is a failure
    assert analyze.classify(f, mid, green_as_camera=True) == "M"           # telling camera files apart
    assert analyze.classify(green_frame([0.2], h=270, w=480), mid, green_as_camera=True) == "R"
    assert analyze.classify(mid, mid) == "M"                                 # a baked-set frame is unchanged


def test_a_hat_tail_vision_leaves_out_is_kept():
    # 12-02-2026: Vision's person matte stops short of a Santa hat's tail and pom-pom; the key alone sees them.
    f = green_frame([0.5])
    f[180:300, 820:900] = (200, 40, 40)                         # the hat's tail, hanging off to the side
    f[180:270, 900:1000] = (200, 40, 40)                        # ...joined to the hat on the head
    vis = np.zeros((H, W), np.float32)
    vis[int(0.25 * H):, 768:1152] = 1
    vis[200:int(0.25 * H), 912:1008] = 1                        # the head, not the hat
    a = green_screen.green_alpha(f, vis)
    assert a[200, 840] > 0.9


def test_clutter_beside_the_screen_is_still_dropped():
    f = green_frame([0.5])
    f[300:700, 100:220] = (90, 90, 90)                          # a light stand, not touching anyone
    vis = np.zeros((H, W), np.float32)
    vis[int(0.25 * H):, 768:1152] = 1
    a = green_screen.green_alpha(f, vis)
    assert a[500, 160] < 0.05


def test_the_sleeves_fading_shadow_is_keyed_in_one_piece():
    # Under a sleeve the shadow fades from black into the cloth through noise that crossed the hue test pixel by
    # pixel, leaving a ragged dark fringe on the desk.
    rng = np.random.default_rng(1)
    f = green_frame([0.5])
    f[900:960, 700:1200] = (25, 25, 28)                         # the sleeve
    fade = np.clip(np.array((10, 24, 11), np.float32) + rng.normal(0, 4, (20, 500, 3)), 0, 255).astype(np.uint8)
    f[960:980, 700:1200] = fade                                 # shadow (measured 6,21,9 to 13,20,14), at the tests edge
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 650:1250] = 1
    a = green_screen.green_alpha(f, vis)
    assert (a[965:975, 750:1150] < 0.5).mean() > 0.95
    assert a[930, 950] > 0.98


SWEATER_DARK, SWEATER_LIGHT = (43, 79, 62), (38, 117, 67)     # 12-11-2026: Connor's green Fair Isle sweater (measured)


def sweater_frame():
    """An anchor in a green knit: dark green yarn with a lighter green pattern, right up to Vision's edge."""
    f = green_frame([0.5])
    body = f[int(0.45 * H):, 768:1152]
    body[...] = SWEATER_DARK
    body[::6, :] = SWEATER_LIGHT                                # the pattern's lighter rows
    body[:, ::7] = SWEATER_LIGHT
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 758:1162] = 1                           # Vision's matte, 10 px loose
    return f, vis


def test_a_green_sweater_is_kept_whole():
    # 12-11-2026: the lighter green yarn matched the tablecloth-shadow hue test and the darker yarn sat on the key's
    # soft ramp, so the sweater came out speckled and see-through over the set, worst near the shoulders.
    f, vis = sweater_frame()
    a = green_screen.green_alpha(f, vis)
    inside = a[int(0.5 * H):1000, 790:1130]
    assert inside.min() > 0.9
    assert a[800, 760] < 0.05                                   # the key in Vision's loose edge still goes


def test_green_tinted_hair_at_the_top_is_not_a_table_shadow():
    # 12-11-2026: dark hair lit green by the screen (green twice red and blue, but dark) flickered in and out at the
    # top of the head: the contact-shadow test is for the table, under the arms, never the hair.
    f = green_frame([0.5])
    f[int(0.22 * H):int(0.26 * H), 900:1020] = (25, 50, 24)     # spill-lit hair strands
    vis = np.zeros((H, W), np.float32)
    vis[int(0.21 * H):, 768:1152] = 1
    a = green_screen.green_alpha(f, vis)
    assert a[int(0.24 * H), 960] > 0.9


def test_despill_leaves_green_clothes_green():
    f = np.zeros((40, 40, 3), np.uint8)
    f[:, :20] = SWEATER_DARK
    f[:, 20:] = (150, 190, 140)                                 # a white shirt with green spill
    a = np.ones((40, 40), np.float32)
    out = green_screen.despill(f, a)
    assert tuple(out[5, 5]) == SWEATER_DARK                     # a green sweater stays green
    assert out[5, 30, 1] == 145                                 # spill is still pulled out



def test_a_dark_green_sleeve_edge_stays_solid():
    # 12-11-2026: the outer edge of a dark green knit sleeve (green about 1.6x red and blue, far darker than the
    # screen) came out fuzzy over the set: the tablecloth-shadow test took it for shadow, and the key's soft ramp made
    # its lighter strands partly see-through.
    rng = np.random.default_rng(3)
    f = np.clip(np.array((70, 130, 72), np.float32) + rng.normal(0, 4, (H, W, 3)), 0, 255).astype(np.uint8)
    f[int(0.45 * H):, 768:1144] = SHIRT                         # the body
    knit = np.zeros((H - int(0.5 * H), 32, 3), np.float32) + (36, 72, 46)
    knit[::3] = (48, 81, 56)                                    # the knit's lighter strands
    f[int(0.5 * H):, 1144:1176] = np.clip(knit + rng.normal(0, 3, knit.shape), 0, 255).astype(np.uint8)
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 768:1180] = 1                           # Vision's matte, 4 px past the sleeve
    a = green_screen.green_alpha(f, vis)
    assert a[int(0.6 * H):1000, 1146:1170].min() > 0.85       # up to 6 px from its edge (was 0.46)
    assert a[800, 1200] < 0.05                                  # the screen beside it still goes


def test_a_dim_strip_of_screen_inside_the_matte_still_keys():
    # A shadowed band of screen (as green-led as the key, only darker) inside Vision's loose edge is still the key:
    # the dark-cloth rule is for pixels already off the key, never for plain key.
    rng = np.random.default_rng(4)
    f = np.clip(np.array((105, 163, 100), np.float32) + rng.normal(0, 3, (H, W, 3)), 0, 255).astype(np.uint8)
    f[int(0.45 * H):, 768:1144] = SHIRT
    f[int(0.5 * H):, 1150:1176] = (36, 94, 40)                  # dim screen beside the body
    vis = np.zeros((H, W), np.float32)
    vis[int(0.24 * H):, 768:1180] = 1
    a = green_screen.green_alpha(f, vis)
    assert a[int(0.6 * H):1000, 1156:1170].max() < 0.1


def test_two_anchors_who_touch_are_still_a_two_shot():
    """12-11-2026: leaning together made one blob, and the two-shot read as a side camera."""
    from green_screen import green_camera
    f = np.zeros((180, 320, 3), np.uint8)
    f[...] = (40, 200, 60)
    f[60:180, 40:275] = (150, 120, 110)                        # 73% of the width, touching
    assert green_camera(f) == "M"
    f[...] = (40, 200, 60)
    f[60:180, 20:185] = (150, 120, 110)                        # one anchor with arms wide: 52%
    assert green_camera(f) == "R"


def test_a_tall_hat_near_the_top_of_the_frame_is_still_an_anchor():
    from green_screen import green_camera
    f = np.zeros((270, 480, 3), np.uint8)
    f[...] = (40, 200, 60)
    f[4:260, 70:240] = (150, 120, 110)                         # 12-11-2026: a Santa hat 4 px from the top
    f[12:260, 262:425] = (150, 120, 110)
    assert green_camera(f) == "M"
    f[0:12, 262:425] = (90, 90, 90)                            # this one runs off the top: a light, not an anchor
    assert green_camera(f) == "R"


def test_spill_on_a_hand_goes_and_a_logo_stays_when_nobody_wears_green():
    """12-09-2026: the rule that keeps green clothes green also kept the tablecloth's light on a hand."""
    from green_screen import despill, wears_green
    f = np.full((600, 900, 3), 190, np.uint8)
    a = np.zeros((600, 900), np.float32)
    a[50:550, 50:850] = 1.0
    green = (45, 120, 60)
    f[535:550, 300:400] = green                                # light from the tablecloth on the hand's rim
    f[200:400, 700:718] = green                                # the screen between an arm and the body
    f[250:300, 300:380] = green                                # a logo
    assert not wears_green([f], [a])
    out = despill(f, a, clothes=False)
    assert out[545, 350, 1] <= 53 and out[300, 709, 1] <= 53 and out[275, 340, 1] == 120
    f[100:400, 100:400] = green
    assert wears_green([f], [a])
    np.testing.assert_array_equal(despill(f, a)[150:350, 150:350], f[150:350, 150:350])
