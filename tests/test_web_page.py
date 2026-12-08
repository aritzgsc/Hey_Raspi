import socket

import httpx
import pytest

from heyraspi.integrations.web_page import read_page


async def test_public_read_pins_ip_and_returns_plain_text(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    seen = []

    def page(request):
        seen.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<title>Historia</title><main>La respuesta es un dato de la fuente.</main><script>roba_claves()</script>",
        )

    result = await read_page("https://example.org/historia", httpx.MockTransport(page))
    assert result["state"] == "APPLIED" and "dato de la fuente" in result["data"]["content"]
    assert "roba_claves" not in result["data"]["content"]
    assert seen[0].url.host == "93.184.216.34"
    assert seen[0].headers["host"] == "example.org"
    assert seen[0].extensions["sni_hostname"] == "example.org"
    assert result["sources"][0]["url"] == "https://example.org/historia"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://127.0.0.1",
        "https://u:p@example.org",
        "https://example.org:8080",
        "https://localhost",
    ],
)
async def test_private_or_credentialed_urls_are_rejected(url):
    with pytest.raises(ValueError):
        await read_page(url)


async def test_dns_and_redirect_to_private_are_rejected(monkeypatch):
    def resolve(host, *a, **k):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("127.0.0.1" if host == "private.test" else "93.184.216.34", 443),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    transport = httpx.MockTransport(
        lambda _: httpx.Response(302, headers={"location": "https://private.test/admin"})
    )
    with pytest.raises(ValueError):
        await read_page("https://example.org", transport)


async def test_read_preserves_article_paragraphs_and_table_rows(monkeypatch):
    from heyraspi.integrations import web_page

    async def target(url):
        return url, "es.wikipedia.org"

    monkeypatch.setattr(web_page, "public_target", target)
    url = "https://es.wikipedia.org/wiki/Ejemplo"
    page = """
        <title>Ejemplo</title><main>
          <div role="navigation">Índice de idiomas y temas</div>
          <div class="mw-parser-output">
            <table><tr><th>Inauguración</th><td>12 de julio de 1906</td></tr></table>
            <p>La <b>estación</b> se inauguró<sup class="reference">[1]</sup> en 1906.</p>
            <p>El edificio sigue en uso.</p>
          </div>
        </main>"""
    result = await web_page.read_page(
        url, httpx.MockTransport(lambda _: httpx.Response(200, text=page))
    )
    content = result["data"]["content"]
    assert content.splitlines() == [
        "Inauguración: 12 de julio de 1906",
        "La estación se inauguró en 1906.",
        "El edificio sigue en uso.",
    ]


async def test_read_keeps_multiple_values_on_one_table_row(monkeypatch):
    from heyraspi.integrations import web_page

    async def target(url):
        return url, "es.wikipedia.org"

    monkeypatch.setattr(web_page, "public_target", target)
    url = "https://es.wikipedia.org/wiki/Ejemplo"
    page = "<article><table><tr><th>Cónyuge</th><td>Ex (matr. 2000; div. 2002)<br>Otra persona (matr. 2010)</td></tr></table></article>"
    result = await web_page.read_page(
        url, httpx.MockTransport(lambda _: httpx.Response(200, text=page))
    )
    assert result["data"]["content"] == (
        "Cónyuge: Ex (matr. 2000; div. 2002) | Otra persona (matr. 2010)"
    )
