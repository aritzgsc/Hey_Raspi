"""Entrada portable del gancho de calidad: utiliza siempre el entorno del proyecto."""

import os
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
python = root / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
raise SystemExit(subprocess.call([str(python), str(root / "scripts/manage.py"), "lint"], cwd=root))
