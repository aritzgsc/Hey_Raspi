"""Maqueta escaneada compartida por la casa. Las coordenadas pertenecen a una revisión."""

import base64
import binascii
import json
import re
import struct
from pathlib import Path
from typing import Annotated, Never

from fastapi import Depends, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from heyraspi.core.models import Identity
from heyraspi.preferences import load_plan

# Permite un GLB de pCon.planner como HouseOfMouse.glb (294 445 980 B).
# Los modelos grandes se guardan en disco y se transfieren por streaming;
# no deben materializarse en memoria o en un BLOB enorme de SQLite.
SCAN_LIMIT = 400_000_000
SCAN_DB_LIMIT = 32_000_000
MAX_JSON_SIZE = 16_000_000
MAX_NODES = 40_000
MAX_ACCESSOR_ELEMENTS = 40_000_000

# Extensiones que el GLTFLoader local (Three.js 0.180.0) puede interpretar sin
# decodificadores adicionales. No ampliarlas sin verificar el visor.
SUPPORTED_REQUIRED_EXTENSIONS = {
    "EXT_mesh_gpu_instancing",
    "EXT_texture_avif",
    "EXT_texture_webp",
    "KHR_lights_punctual",
    "KHR_materials_anisotropy",
    "KHR_materials_clearcoat",
    "KHR_materials_dispersion",
    "KHR_materials_emissive_strength",
    "KHR_materials_ior",
    "KHR_materials_iridescence",
    "KHR_materials_sheen",
    "KHR_materials_specular",
    "KHR_materials_transmission",
    "KHR_materials_unlit",
    "KHR_materials_variants",
    "KHR_materials_volume",
    "KHR_mesh_quantization",
    "KHR_texture_transform",
}
UNSUPPORTED_COMPRESSION = {
    "KHR_draco_mesh_compression": "Draco",
    "EXT_meshopt_compression": "Meshopt",
    "KHR_texture_basisu": "KTX2/BasisU",
}
INLINE_RESOURCE = re.compile(
    r"^data:(image/(?:png|jpeg|webp|avif)|application/octet-stream);base64,([A-Za-z0-9+/=]+)$",
    re.IGNORECASE,
)


def _reject(reason: str) -> Never:
    raise HTTPException(status_code=422, detail=reason)


class ScanPin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    point: tuple[
        Annotated[float, Field(ge=-20, le=20)],
        Annotated[float, Field(ge=-20, le=20)],
        Annotated[float, Field(ge=-20, le=20)],
    ]


def _buffer_from_uri(uri: str, *, image: bool) -> int:
    """Solo recursos autoincluidos (nunca rutas, URLs, ni descargas de terceros)."""
    match = INLINE_RESOURCE.fullmatch(uri) if isinstance(uri, str) else None
    if not match or (image and not match.group(1).lower().startswith("image/")):
        _reject(
            "El GLB referencia imágenes o datos externos. "
            "Al exportar, incrusta todos los recursos en el archivo .glb."
        )
    try:
        return len(base64.b64decode(match.group(2), validate=True))
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(422, "El GLB contiene un recurso incrustado dañado.") from exc


def validate_glb(data: bytes):
    """Comprueba la estructura y la compatibilidad antes de guardar el modelo.

    Evitamos recursos externos y extensiones que necesitan decodificadores no
    incluidos en el visor. El navegador hace además una previsualización real.
    """
    if len(data) < 20:
        _reject("El archivo es demasiado corto para ser un GLB 2.0 válido.")
    magic, version, total, length, chunk = struct.unpack_from("<4sIII4s", data)
    if magic != b"glTF" or version != 2:
        _reject("El archivo no es un GLB binario de versión 2.0.")
    if total != len(data):
        _reject("El GLB está incompleto o su tamaño interno es incorrecto.")
    if chunk != b"JSON" or not 0 < length <= MAX_JSON_SIZE or 20 + length > total:
        _reject("La descripción JSON del GLB es inválida o supera los 8 MB.")
    try:
        doc = json.loads(data[20 : 20 + length])
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise HTTPException(422, "El GLB contiene una descripción JSON dañada.") from exc
    if not isinstance(doc, dict):
        _reject("La descripción del GLB no es un objeto válido.")
    asset = doc.get("asset")
    if not isinstance(asset, dict) or asset.get("version") != "2.0":
        _reject("El contenido del modelo no declara glTF 2.0.")
    if not isinstance(doc.get("meshes"), list) or not doc["meshes"]:
        _reject("El modelo no contiene mallas 3D.")

    offset = 20 + length
    bin_size = 0
    if offset < total:
        if total - offset < 8:
            _reject("El bloque binario del GLB está incompleto.")
        bin_size, kind = struct.unpack_from("<I4s", data, offset)
        if kind != b"BIN\x00" or offset + 8 + bin_size != total:
            _reject("La estructura de bloques del GLB no es compatible.")

    used_list, required_list = doc.get("extensionsUsed", []), doc.get("extensionsRequired", [])
    if (
        not isinstance(used_list, list)
        or not isinstance(required_list, list)
        or any(not isinstance(x, str) for x in used_list + required_list)
    ):
        _reject("El listado de extensiones del GLB es inválido.")
    used, required = set(used_list), set(required_list)
    for ext, name in UNSUPPORTED_COMPRESSION.items():
        if ext in used or ext in required:
            _reject(
                f"El modelo usa compresión {name}, que el visor aún no decodifica. "
                "Vuelve a exportarlo sin esa compresión."
            )
    unknown = required - SUPPORTED_REQUIRED_EXTENSIONS
    if unknown:
        _reject(
            "El visor no admite una extensión requerida por este modelo: "
            + ", ".join(sorted(unknown))
            + "."
        )

    buffers = doc.get("buffers", [])
    if not isinstance(buffers, list) or not buffers:
        _reject("El modelo no contiene datos geométricos de vértices.")
    sizes = []
    for index, buffer in enumerate(buffers):
        if not isinstance(buffer, dict) or not isinstance(buffer.get("byteLength"), int):
            _reject("Los datos binarios del GLB tienen una longitud inválida.")
        declared = buffer["byteLength"]
        if declared <= 0:
            _reject("El GLB contiene un bloque de datos vacío.")
        if "uri" in buffer:
            available = _buffer_from_uri(buffer["uri"], image=False)
        elif index == 0:
            available = bin_size
        else:
            _reject("Un bloque binario del GLB no tiene datos incrustados.")
        if declared > available:
            _reject("La geometría del GLB referencia datos que no existen.")
        sizes.append(declared)

    images = doc.get("images", [])
    if not isinstance(images, list):
        _reject("El listado de imágenes del GLB es inválido.")
    for image in images:
        if not isinstance(image, dict):
            _reject("Una imagen del GLB tiene un formato inválido.")
        if "uri" in image:
            _buffer_from_uri(image["uri"], image=True)

    nodes = doc.get("nodes", [])
    if not isinstance(nodes, list) or len(nodes) > MAX_NODES:
        _reject("El GLB contiene más de 20 000 nodos; simplifica el modelo.")
    views = doc.get("bufferViews", [])
    if not isinstance(views, list):
        _reject("El listado de vistas binarias del GLB es inválido.")
    for view in views:
        if not isinstance(view, dict):
            _reject("El GLB contiene una vista binaria inválida.")
        buffer_index = view.get("buffer")
        start, span = view.get("byteOffset", 0), view.get("byteLength")
        if (
            not isinstance(buffer_index, int)
            or buffer_index < 0
            or buffer_index >= len(sizes)
            or not isinstance(start, int)
            or not isinstance(span, int)
            or start < 0
            or span <= 0
            or start + span > sizes[buffer_index]
        ):
            _reject("El GLB tiene referencias a datos binarios fuera de sus límites.")
    accessors = doc.get("accessors", [])
    if not isinstance(accessors, list):
        _reject("El listado de atributos del GLB es inválido.")
    if any(
        not isinstance(accessor, dict)
        or not isinstance(accessor.get("count"), int)
        or accessor["count"] <= 0
        for accessor in accessors
    ):
        _reject("El GLB tiene atributos de geometría inválidos.")
    if sum(accessor["count"] for accessor in accessors) > MAX_ACCESSOR_ELEMENTS:
        _reject("El GLB contiene demasiados vértices; simplifica la geometría.")


def _scan_directory(store) -> Path:
    """Ruta privada asociada al archivo SQLite; nunca se sirve como estático."""
    return store.path.parent / (store.path.stem + "-house-scans")


def _scan_file(store, revision: str) -> Path:
    # La ruta deriva únicamente de nuestro propio SHA-256, nunca de la URL.
    return _scan_directory(store) / (revision + ".glb")


def register_scan(app, store, user, admin):
    user_dep, admin_dep = Depends(user), Depends(admin)

    @app.get("/api/v1/home/scan")
    def status(person: Identity = user_dep):
        rows = store.rows("SELECT revision, pins FROM house_scan WHERE id=1")
        return (
            {"revision": rows[0]["revision"], "pins": json.loads(rows[0]["pins"])}
            if rows
            else {"revision": None, "pins": {}}
        )

    @app.get("/api/v1/home/scan/model/{revision}")
    def model(revision: str, person: Identity = user_dep):
        rows = store.rows("SELECT model FROM house_scan WHERE id=1 AND revision=?", (revision,))
        if not rows:
            raise HTTPException(404, "El escaneo ha cambiado. Vuelve a abrir el plano.")
        saved = rows[0]["model"]
        if saved:
            # Compatibilidad con las maquetas pequeñas guardadas anteriormente.
            return Response(content=saved, media_type="model/gltf-binary")
        path = _scan_file(store, revision)
        if not path.is_file():
            raise HTTPException(404, "El archivo GLB guardado ya no está disponible.")
        return FileResponse(path, media_type="model/gltf-binary")

    @app.put("/api/v1/home/scan/model", status_code=410)
    def retired_upload(person: Identity = admin_dep):
        raise HTTPException(410, "Importa un plano editable desde Plano.")

    @app.put("/api/v1/home/scan/pins/{entity_id}")
    def pin(entity_id: str, body: ScanPin, person: Identity = admin_dep):
        with store.lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            registered = store.rows(
                "SELECT 1 FROM entity JOIN device ON device.id=entity.device_id WHERE entity.id=? AND device.revoked_at IS NULL",
                (entity_id,),
            )
            if not registered and not any(
                c.entity_id == entity_id for c in load_plan(store).controls
            ):
                raise HTTPException(422, "Elige un dispositivo registrado.")
            rows = store.rows("SELECT pins FROM house_scan WHERE revision=?", (body.revision,))
            if not rows:
                raise HTTPException(409, "El escaneo ha cambiado. Vuelve a abrir el plano.")
            pins = json.loads(rows[0]["pins"])
            pins[entity_id] = body.point
            store.db.execute("UPDATE house_scan SET pins=? WHERE id=1", (json.dumps(pins),))
        return {"pins": pins}

    @app.delete("/api/v1/home/scan/model/{revision}")
    def remove(revision: str, person: Identity = admin_dep):
        if not store.execute("DELETE FROM house_scan WHERE revision=?", (revision,)).rowcount:
            raise HTTPException(409, "El escaneo ha cambiado. Vuelve a abrir el plano.")
        _scan_file(store, revision).unlink(missing_ok=True)
        return Response(status_code=204)
