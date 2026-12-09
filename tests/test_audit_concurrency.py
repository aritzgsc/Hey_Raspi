from concurrent.futures import ThreadPoolExecutor

from heyraspi.memory.store import Store


def test_two_services_can_append_without_losing_or_breaking_audit(tmp_path):
    path = tmp_path / "s.sqlite"
    first, second = Store(path), Store(path)

    def append(index):
        (first if index % 2 else second).audit("alice", "web", "parallel", {"index": index})

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(append, range(100)))
    assert len(first.rows("SELECT seq FROM audit")) == 100
    assert first.verify_audit()
    first.close()
    second.close()
