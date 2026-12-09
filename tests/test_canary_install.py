import io
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from install_canary import REQUIRED_FILES, extract_archive


def make_archive(path: Path, entries: list[tuple[str, bytes]]) -> None:
    with tarfile.open(path, "w:bz2") as archive:
        for name, content in entries:
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))


def test_canary_extractor_writes_only_expected_basenames(tmp_path):
    archive = tmp_path / "model.tar.bz2"
    entries = [(f"package/{name}", name.encode()) for name in REQUIRED_FILES]
    make_archive(archive, entries)

    destination = tmp_path / "canary-int8"
    extract_archive(archive, destination)

    assert {path.name for path in destination.iterdir()} == set(REQUIRED_FILES)
    for name in REQUIRED_FILES:
        assert (destination / name).read_bytes() == name.encode()


def test_canary_extractor_rejects_missing_files(tmp_path):
    archive = tmp_path / "incomplete.tar.bz2"
    make_archive(archive, [("package/encoder.int8.onnx", b"encoder")])

    with pytest.raises(ValueError, match="Faltan archivos"):
        extract_archive(archive, tmp_path / "model")


def test_canary_extractor_rejects_duplicate_model_files(tmp_path):
    archive = tmp_path / "duplicate.tar.bz2"
    entries = [
        ("one/encoder.int8.onnx", b"encoder-a"),
        ("two/encoder.int8.onnx", b"encoder-b"),
        ("package/decoder.int8.onnx", b"decoder"),
        ("package/tokens.txt", b"tokens"),
    ]
    make_archive(archive, entries)

    with pytest.raises(ValueError, match="más de un archivo"):
        extract_archive(archive, tmp_path / "model")
