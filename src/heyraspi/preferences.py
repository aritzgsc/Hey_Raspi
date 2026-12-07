"""Preferencias del hogar y del audio, guardadas en SQLite."""

import json
from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, TypeAdapter, field_validator


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    home_name: str = Field(default="Mi casa", min_length=1, max_length=50)
    theme: Literal["dark", "light", "system"] = "dark"
    accent: Literal["mint", "amber", "blue", "rose"] = "mint"
    motion: bool = True
    language: Literal["es", "en"] = "es"
    voice: Literal["davefx", "daniela", "am_fenrir", "af_heart"] = "davefx"
    stt_engine: Literal["whisper", "canary"] = "whisper"
    speed: float = Field(default=1.0, ge=0.7, le=1.4)
    volume: float = Field(default=0.8, ge=0, le=1)
    input_device: int | None = Field(default=None, ge=0, le=300)
    output_device: int | None = Field(default=None, ge=0, le=300)
    progress_voice: bool = True
    prepare_on_start: bool = True
    city: str = Field(default="", max_length=70)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    weather_provider: Literal["google", "open_meteo"] = "google"
    news_source: Literal["bbc", "elpais"] = "bbc"
    internet_enabled: bool = True
    allow_calendar_voice: bool = False


class PersonalPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    theme: Literal["dark", "light", "system"] = "dark"
    accent: Literal["mint", "amber", "blue", "rose"] = "mint"
    motion: bool = True
    briefing: Literal["brief", "standard", "detailed"] = "standard"
    calendar_voice: bool = False


def personal_preferences(store, owner: str) -> PersonalPreferences:
    rows = store.rows("SELECT value FROM setting WHERE key=?", ("personal.preferences." + owner,))
    if rows:
        return PersonalPreferences.model_validate_json(rows[0]["value"])
    shared = preferences(store)
    return PersonalPreferences(theme=shared.theme, accent=shared.accent, motion=shared.motion)


def preferences(store) -> Preferences:
    rows = store.rows("SELECT value FROM setting WHERE key='app.preferences'")
    if not rows:
        return Preferences()
    from heyraspi.voice.catalog import RETIRED_VOICES

    data = json.loads(rows[0]["value"])
    if data.get("voice") in RETIRED_VOICES:
        data["voice"] = RETIRED_VOICES[data["voice"]]
    return Preferences.model_validate(data)


def save_value(store, key: str, value: dict) -> None:
    store.execute(
        "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )
