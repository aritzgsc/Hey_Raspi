"""Verify the deterministic separation of the inline Rollup worker."""
import base64
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "install_browser_wake",
    Path(__file__).resolve().parents[1] / "scripts" / "install_browser_wake.py",
)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def fixture_bundle():
    body = b"// RecognizerWorker createNamedFunction\n" + b"// worker\n" * 120
    encoded = base64.b64encode(b"function () {\n" + body)
    bundle = b"var Factory = createBase64WorkerFactory('" + encoded + b"', null, false);"
    return bundle, body


def test_separate_worker():
    bundle, body = fixture_bundle()
    main, worker = installer.separate_worker(bundle)
    assert worker == body
    assert b"new Worker" in main
    assert b"/static/wake-assets/vosk-worker.js" in main
    assert b"createBase64WorkerFactory(" not in main


@pytest.mark.parametrize("source", [b"", b"unknown", fixture_bundle()[0] * 2])
def test_unexpected_bundle_fails_closed(source):
    with pytest.raises(ValueError):
        installer.separate_worker(source)


def upstream_worker_fixture():
    return b"""
this.Vosk.FS.mkdir(storagePath);
this.Vosk.FS.mount(this.Vosk.IDBFS, {}, storagePath);
return this.Vosk.syncFilesystem(true);
return this.Vosk.downloadAndExtract(fullModelUrl.toString(), modelPath);
return this.Vosk.syncFilesystem(false);
this.model = new this.Vosk.Model(modelPath);
"""


def test_memory_only_worker_preserves_model_loading():
    original = upstream_worker_fixture()
    patched = installer.memory_only_worker(original)
    assert b"FS.mkdir(storagePath)" in patched
    assert b"downloadAndExtract(fullModelUrl.toString(), modelPath)" in patched
    assert b"new this.Vosk.Model(modelPath)" in patched
    assert b"FS.mount(" not in patched
    assert b"syncFilesystem(" not in patched
    assert patched.count(b"return Promise.resolve();") == 2


def test_memory_only_worker_fails_closed():
    with pytest.raises(ValueError):
        installer.memory_only_worker(b"unknown")
    with pytest.raises(ValueError):
        installer.memory_only_worker(upstream_worker_fixture().replace(b"return this.Vosk.syncFilesystem(false);", b""))


@pytest.mark.parametrize("layout", [2, 3])
def test_upgrade_existing_assets_without_network(tmp_path, monkeypatch, layout):
    monkeypatch.setattr(installer, "ASSETS", tmp_path)
    worker = upstream_worker_fixture()
    if layout == 3:
        worker = installer.memory_only_worker(worker)
    (tmp_path / "vosk-worker.js").write_bytes(worker)
    (tmp_path / "vosk.js").write_bytes(b"client")
    (tmp_path / "model.tar.gz").write_bytes(b"model")
    import json
    (tmp_path / "ready.json").write_text(json.dumps({
        "version": installer.VERSION, "model": installer.MODEL, "layout": layout,
    }))
    def no_network(*args):
        pytest.fail("Existing layout must not download anything")
    monkeypatch.setattr(installer, "download", no_network)
    installer.main()
    assert installer.ready()
    assert (tmp_path / "model.tar.gz").read_bytes() == b"model"
    assert (tmp_path / "vosk.js").read_bytes() == b"client"
    patched = (tmp_path / "vosk-worker.js").read_bytes()
    assert b"syncFilesystem(" not in patched
    assert b"heyRaspiLoadModel(this.Vosk, fullModelUrl.toString(), modelPath)" in patched
    assert b"this.Vosk.downloadAndExtract(" not in patched
    assert installer.direct_model_worker(patched) == patched
    installer.main()


def test_direct_loader_rejects_unexpected_worker():
    with pytest.raises(ValueError, match="extracción"):
        installer.direct_model_worker(upstream_worker_fixture().replace(
            b"return this.Vosk.downloadAndExtract(fullModelUrl.toString(), modelPath);", b""
        ))
