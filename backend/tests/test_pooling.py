"""Pure search checks. The integration suite in test_pool_api.py also uses real local OSRM."""
import pytest

from app.pooling import Rules, Shift, Rider, orders, overlap, samples, schedule


def test_directed_tolerance():
    a = samples([(77.35, 28.52), (77.36, 28.52)], 35)
    b = samples([(77.35, 28.52015), (77.36, 28.52015)], 35)
    c = samples([(77.36, 28.52), (77.35, 28.52)], 35)
    d = samples([(77.35, 28.521), (77.36, 28.521)], 35)
    assert overlap(a, b, 35) == pytest.approx(1)
    assert overlap(a, c, 35) == overlap(a, d, 35) == 0


def test_precedence():
    assert len(orders(3)) > 36
    for order in orders(3):
        assert all(order.index(i) < order.index(i+1) for i in (0, 2, 4))


def test_limiter_and_weights():
    with pytest.raises(ValueError):
        Rules(weights=(.1,)*5)
    with pytest.raises(ValueError):
        Rules(pool=25)


def test_timing_and_detour_exclude_even_with_perfect_overlap_weight():
    riders = [Rider(str(i), "u", "q", "r", "h", "o", (), (), 36000, 900) for i in range(2)]
    solos = {r: {"duration": 550, "distance": 3000} for r in riders}
    def assess(**kw):
        return schedule(riders, Shift(True, 32000, 37000, 2), Rules(weights=(0, 1, 0, 0, 0), **kw),
                        (0, 2, 1, 3), [(120, 500), (480, 2500), (150, 750)], solos)
    assert assess()[0] is not None
    assert assess(extra=30)[1] == "detour"
    assert assess(extra_m=100)[1] == "detour"
    assert assess(wait=60)[1] == "time window"
