"""La limpieza solo puede retirar cachés regenerables del proyecto."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from project_clean import clean_project


def workspace(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "pyproject.toml").write_text("[project]\nname='example'\n")
    (tmp_path / "src").mkdir()
    for name in (
        ".env",
        ".local/state/heyraspi.sqlite",
        ".local/state/secret.key",
        ".local/models/model.onnx",
        ".venv/keep.txt",
        "reports/keep.json",
        "docs/keep.md",
        "src/app.py",
    ):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("keep")
    for name in (
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "src/package/__pycache__",
        "tests/__pycache__",
    ):
        folder = tmp_path / name
        folder.mkdir(parents=True)
        (folder / "cache.bin").write_bytes(b"cache")
    return tmp_path


def test_dry_run_changes_nothing(tmp_path):
    root = workspace(tmp_path)
    result = clean_project(root, dry_run=True)
    assert len(result) == 5
    assert all((root / item["path"]).exists() for item in result)
    assert sum(item["bytes"] for item in result) == 25


def test_cleanup_preserves_data_models_sources_and_evidence(tmp_path):
    root = workspace(tmp_path)
    result = clean_project(root)
    assert len(result) == 5
    assert all(not (root / item["path"]).exists() for item in result)
    assert (root / ".local/state/heyraspi.sqlite").read_text() == "keep"
    assert (root / ".local/state/secret.key").read_text() == "keep"
    assert (root / ".local/models/model.onnx").read_text() == "keep"
    assert (root / ".env").read_text() == "keep"
    assert (root / ".venv/keep.txt").read_text() == "keep"
    assert (root / "src/app.py").read_text() == "keep"
    assert (root / "reports/keep.json").read_text() == "keep"
    assert (root / "docs/keep.md").read_text() == "keep"
    assert clean_project(root) == []


def test_wrong_workspace_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="proyecto"):
        clean_project(tmp_path)


def test_symbolic_cache_cannot_delete_outside_workspace(tmp_path):
    root = workspace(tmp_path / "project")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    try:
        (root / "src/__pycache__").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Este sistema no permite crear enlaces simbólicos")
    clean_project(root)
    assert (outside / "keep.txt").read_text() == "keep"
    assert (root / "src/__pycache__").is_symlink()


def test_locked_cache_is_reported_and_other_caches_are_removed(tmp_path, monkeypatch):
    import project_clean

    root = workspace(tmp_path)
    remove = project_clean.shutil.rmtree

    def locked(path):
        if path.name == ".pytest_cache":
            raise PermissionError("Caché bloqueada por el sistema")
        remove(path)

    monkeypatch.setattr(project_clean.shutil, "rmtree", locked)
    result = clean_project(root)
    kept = [item for item in result if item["status"] == "kept"]
    assert [item["path"] for item in kept] == [".pytest_cache"]
    assert (root / ".pytest_cache/cache.bin").read_bytes() == b"cache"
    assert not (root / "src/package/__pycache__").exists()
    assert (root / ".local/state/secret.key").read_text() == "keep"


def test_command_without_arguments_shows_help():
    import subprocess

    result = subprocess.run(
        [sys.executable, "-X", "utf8", "scripts/manage.py"],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0
    assert "check-docs" in result.stdout
    assert "clean" in result.stdout
    assert "arrancar.cmd" in result.stdout
