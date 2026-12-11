"""Comprueba los documentos vigentes y sus destinos locales."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def test_documentation_navigation_has_no_missing_local_targets():
    files = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"), ROOT / "reports/README.md"]
    broken = []
    for file in files:
        for target in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", file.read_text(encoding="utf-8")):
            link = urlsplit(target.strip().strip("<>"))
            if link.scheme or link.netloc or not link.path:
                continue
            if not (file.parent / unquote(link.path)).exists():
                broken.append(str(file.relative_to(ROOT)) + " → " + link.path)
    assert not broken, "\n".join(broken)


def test_essential_documentation_is_present():
    for name in (
        "docs/README.md",
        "docs/DEPLOYMENT.md",
        "docs/GETTING_STARTED.md",
        "docs/HARDWARE_PRUEBAS.md",
        "docs/MQTT.md",
        "docs/VOICE.md",
        "docs/CONCEPTOS_TECNICOS.md",
        "docs/LAYA_P3.md",
        "training/p3/HEY_RASPI_LAYA_P3_40k.ipynb",
        "training/p3/dataset_manifest.json",
        "training/p3/metrics.json",
        "docs/KNOWLEDGE_BASE.md",
        "docs/USER_GUIDE.md",
        "docs/MAINTENANCE.md",
        "docs/AGENT_PROTOCOL.md",
        "docs/HTTPS.md",
        "docs/MUSIC.md",
        "docs/TELEGRAM.md",
        "docs/assets/raspi-portada.svg",
        "docs/assets/raspi-arquitectura.svg",
        "docs/assets/raspi-flujo.svg",
        "docs/assets/raspi-montaje.svg",
        "docs/assets/raspi-rendimiento.svg",
        "docs/assets/raspi-voz.svg",
        "reports/README.md",
    ):
        assert (ROOT / name).is_file(), name


def test_readme_explains_startup_and_points_to_documentation():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "arrancar.cmd" in text
    assert "http://127.0.0.1:8765" in text
    assert "docs/README.md" in text
    assert "docs/MAINTENANCE.md" in text
    assert "ARCHITECTURE.md" in text
    assert "CONTRIBUTING.md" in text


def test_standard_entry_documents_are_present():
    for name in ("README.md", "ARCHITECTURE.md", "CONTRIBUTING.md", "SECURITY.md"):
        assert (ROOT / name).is_file(), name
