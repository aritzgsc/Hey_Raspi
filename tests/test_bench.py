import pytest
from bench_support import scaling


def test_speedup_efficiency_and_amdahl_use_measured_inputs():
    r = scaling(10.0, 4.0, 4)
    assert r["speedup"] == 2.5
    assert r["efficiency"] == 0.625
    assert r["sequential_fraction"] == pytest.approx(0.2)
    with pytest.raises(ValueError):
        scaling(1, 0, 4)
