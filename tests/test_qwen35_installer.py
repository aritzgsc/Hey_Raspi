import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from install_qwen35_08b import sha256_file


def test_qwen35_candidate_hash_helper(tmp_path):
    model = tmp_path / "candidate.gguf"
    model.write_bytes(b"small test fixture")
    assert sha256_file(model) == hashlib.sha256(b"small test fixture").hexdigest()
