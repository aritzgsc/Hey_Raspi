"""Catálogo curado y migración de preferencias sin perder los ajustes del hogar."""

import pytest

from heyraspi.memory.store import Store
from heyraspi.preferences import preferences, save_value
from heyraspi.voice.catalog import VOICES


def test_catalog_has_one_voice_per_gender_in_each_language():
    assert set(VOICES) == {"davefx", "daniela", "am_fenrir", "af_heart"}
    assert [v[1] for v in VOICES.values()].count("es") == 2
    assert [v[1] for v in VOICES.values()].count("en") == 2


@pytest.mark.parametrize(
    "old,new",
    [
        ("em_alex", "davefx"),
        ("sharvard", "davefx"),
        ("ef_dora", "daniela"),
        ("lessac", "af_heart"),
        ("am_michael", "am_fenrir"),
    ],
)
def test_old_voice_migrates_without_resetting_other_preferences(tmp_path, old, new):
    store = Store(tmp_path / "prefs.sqlite")
    try:
        save_value(
            store,
            "app.preferences",
            {"voice": old, "home_name": "Casa Aritz", "volume": 0.6, "output_device": None},
        )
        result = preferences(store)
        assert result.voice == new
        assert result.home_name == "Casa Aritz"
        assert result.volume == 0.6
        assert result.output_device is None
    finally:
        store.close()
