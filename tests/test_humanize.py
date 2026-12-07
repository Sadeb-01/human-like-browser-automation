import math

from hba.humanize import bezier_path, keystroke_delays


def test_bezier_starts_and_ends_at_targets():
    path = bezier_path((10, 10), (400, 300), points=30)
    assert len(path) == 30
    assert path[0] == (10.0, 10.0)
    assert path[-1] == (400.0, 300.0)


def test_bezier_is_curved_not_straight():
    path = bezier_path((0, 0), (200, 0), points=25, curvature=0.3)
    # A straight line would keep y == 0 for every point.
    assert any(abs(y) > 1 for _, y in path)


def test_bezier_distance_is_sane():
    start, end = (50, 50), (350, 250)
    path = bezier_path(start, end, points=40)
    travelled = sum(math.dist(a, b) for a, b in zip(path, path[1:], strict=False))
    straight = math.dist(start, end)
    assert straight * 0.9 <= travelled <= straight * 2.5


def test_keystroke_delays_are_human_scale():
    delays = keystroke_delays("hello world, this is a test.")
    assert len(delays) == len("hello world, this is a test.")
    assert all(0.005 <= d <= 2.0 for d in delays)
    assert sum(delays) > 0.5


def test_punctuation_pauses_longer():
    plain = sum(keystroke_delays("aaaaaaaaaa")) / 10
    spaced = sum(keystroke_delays("a a a a a a a a a a")) / 10
    assert spaced > plain
