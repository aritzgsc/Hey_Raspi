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


class PlanPiece(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    kind: Literal[
        "monitor",
        "coatstand",
        "mirror",
        "oven",
        "washer",
        "floorlamp",
        "shoeunit",
        "taskchair",
        "sectional",
        "lounger",
        "shower",
        "toilet",
        "soundbar",
        "console",
        "hob",
        "planter",
        "stool",
        "railing",
        "custom",
        "wall",
        "door",
        "window",
        "sofa",
        "armchair",
        "bench",
        "bed",
        "single",
        "nightstand",
        "wardrobe",
        "shelf",
        "desk",
        "dining",
        "coffee",
        "chair",
        "island",
        "sink",
        "fridge",
        "bathtub",
        "vanity",
        "rug",
        "plant",
        "tv",
    ]
    x: float = Field(ge=0, le=100)
    y: float = Field(ge=0, le=100)
    width: float = Field(ge=0.05, le=100)
    depth: float = Field(ge=0.05, le=100)
    height: float = Field(ge=0.01, le=10)
    elevation: float = Field(default=0, ge=0, le=10)
    angle: float = Field(default=0, ge=-360, le=360)


class PlanFixture(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    entity_id: str = Field(pattern=r"^fixture\.[a-z0-9_]{1,40}$")
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["light", "sensor", "cover", "speaker", "tv"]
    simulate: bool = False
    panel_url: str | None = Field(default=None, max_length=2048)

    @field_validator("panel_url")
    @classmethod
    def valid_panel(cls, value):
        return LinkedControl.panel_url(value) if value else None

    linked_id: str | None = Field(default=None, pattern=r"^[a-z_]+\.[a-z0-9_]{1,60}$")


class Room(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    name: str = Field(min_length=1, max_length=50)
    pieces: list[PlanPiece] = Field(default_factory=list, max_length=100)
    # Legacy field retained for old plans; furniture is rendered only from Room.pieces.
    furnished: bool = False
    perimeter: bool = True
    ceiling_m: float = Field(default=2.6, ge=0.5, le=10)
    x: float = Field(ge=0, le=99.9)
    y: float = Field(ge=0, le=99.9)
    width: float = Field(default=35, ge=0.1, le=100)
    height: float = Field(default=35, ge=0.1, le=100)
    color: Literal["mint", "amber", "blue", "rose"] = "mint"


class Placement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: str = Field(max_length=80, pattern=r"^[a-z_]+\.[a-z0-9_]+$")
    room_id: str = Field(max_length=40)
    angle: float = Field(default=0, ge=-360, le=360, exclude_if=lambda value: value == 0)
    x: float = Field(default=50, ge=0, le=100)
    y: float = Field(default=50, ge=0, le=100)


class LinkedControl(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    entity_id: str = Field(pattern=r"^panel\.[a-z0-9_]{1,40}$")
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["cover", "tv", "speaker"]
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def panel_url(cls, value: str) -> str:
        address = TypeAdapter(AnyHttpUrl).validate_python(value)
        if address.username or address.password:
            raise ValueError("La dirección del panel debe estar libre de credenciales.")
        return str(address)


class FloorPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    width_m: float = Field(default=20, ge=5, le=100)
    depth_m: float | None = Field(default=None, ge=1, le=100)
    dwelling: Literal["house", "apartment"] = "house"
    fixtures: list[PlanFixture] = Field(default_factory=list, max_length=100)
    view: Literal["imported", "builder"] = "builder"
    controls: list[LinkedControl] = Field(default_factory=list, max_length=40)
    rooms: list[Room] = Field(default_factory=list, max_length=30)
    placements: list[Placement] = Field(default_factory=list, max_length=100)


def preferences(store) -> Preferences:
    rows = store.rows("SELECT value FROM setting WHERE key='app.preferences'")
    if not rows:
        return Preferences()
    from heyraspi.voice.catalog import RETIRED_VOICES

    data = json.loads(rows[0]["value"])
    if data.get("voice") in RETIRED_VOICES:
        data["voice"] = RETIRED_VOICES[data["voice"]]
    return Preferences.model_validate(data)


def load_plan(store) -> FloorPlan:
    rows = store.rows("SELECT value FROM setting WHERE key='home.plan'")
    return FloorPlan.model_validate_json(rows[0]["value"]) if rows else FloorPlan()


def save_value(store, key: str, value: dict) -> None:
    store.execute(
        "INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )


def validate_plan(store, body: FloorPlan) -> None:
    ids = [room.id for room in body.rooms]
    if len(ids) != len(set(ids)) or any(
        room.x + room.width > 100.000001 or room.y + room.height > 100.000001 for room in body.rooms
    ):
        raise ValueError(
            "Las habitaciones deben tener un nombre de referencia único y caber en el plano.",
        )
    for room in body.rooms:
        if len({piece.id for piece in room.pieces}) != len(room.pieces):
            raise ValueError("Revisa las piezas repetidas de la estancia.")
    links = {
        r["id"]: r["class"]
        for r in store.rows(
            """SELECT e.id,e.class FROM entity e JOIN device d ON d.id=e.device_id
               LEFT JOIN simulated_replacement r ON r.entity_id=e.id
               WHERE d.revoked_at IS NULL AND r.entity_id IS NULL"""
        )
    }
    entity_ids = set(links)
    controls = {c.entity_id for c in body.controls}
    if len(controls) != len(body.controls) or not controls.issubset(
        p.entity_id for p in body.placements
    ):
        raise ValueError("Cada panel necesita una referencia única y una posición.")
    fixtures = {f.entity_id for f in body.fixtures}
    if len(fixtures) != len(body.fixtures):
        raise ValueError("Cada dispositivo del plano necesita una referencia única.")
    assigned = [f.linked_id for f in body.fixtures if f.linked_id]
    if len(set(assigned)) != len(assigned) or any(
        f.linked_id and links.get(f.linked_id) != f.kind for f in body.fixtures
    ):
        raise ValueError("Comprueba el tipo y la disponibilidad de los dispositivos vinculados.")
    entity_ids.update(controls | fixtures)
    placed = [item.entity_id for item in body.placements]
    if len(placed) != len(set(placed)) or any(
        item.room_id not in ids or item.entity_id not in entity_ids for item in body.placements
    ):
        raise ValueError("Revisa la habitación y el dispositivo de cada posición.")
