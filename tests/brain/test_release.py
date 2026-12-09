import pytest

from heyraspi.integrations.structured_facts import structured_fact


@pytest.mark.parametrize("version", ["3.20.5", "4.8.1", "3.92.0a1", ""])
async def test_official_release(version):
    async def fetch(url, **kwargs):
        assert url == "https://www.python.org/downloads/"
        return f'<a href="https://www.python.org/ftp/python/{version}/Python-{version}.tar.xz">Download Python {version}</a>'.encode()

    result = await structured_fact("¿Cuál es la última versión estable de Python?", None, fetch)
    if version and "a" not in version:
        assert result["verified_fact"] and version in result["text"] and result["retrieved_at"]
    else:
        assert result["state"] == "UNKNOWN"
