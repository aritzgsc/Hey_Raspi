import httpx

from heyraspi.integrations.document_search import document_search


async def test_document_search_preserves_original_and_uses_rewrite_without_news():
    requests = []

    def serve(request):
        requests.append(request.url)
        if request.url.host == "es.wikipedia.org":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "title": "Biblioteca del Valle",
                                "fullurl": "https://es.wikipedia.org/wiki/Biblioteca_del_Valle",
                                "extract": "La Biblioteca del Valle se fundó en 1910.",
                            }
                        ]
                    }
                },
            )
        if request.url.host == "www.bing.com":
            return httpx.Response(
                200,
                text=(
                    "<rss><channel><item><title>Construcción de una carretera</title>"
                    "<link>https://example.com/carretera</link><description>El nuevo tramo</description>"
                    "</item></channel></rss>"
                ),
            )
        if request.url.host == "es.search.yahoo.com":
            return httpx.Response(
                307, headers={"Location": "https://search.yahoo.com/search?p=archivo"}
            )
        return httpx.Response(404)

    question, keywords = (
        "¿Cuándo se fundó la Biblioteca del Valle?",
        "Biblioteca del Valle fundación",
    )
    sources, stats = await document_search(
        question, keywords, "es", "reference", httpx.MockTransport(serve)
    )
    assert sources[0]["snippet"].endswith("1910.")
    assert len(sources) == 1
    assert stats["providers"] == ["bing", "wikipedia"]
    assert any(url.params.get("q") == question for url in requests)
    assert any(url.params.get("gsrsearch") == keywords for url in requests)
    assert any(url.host == "search.yahoo.com" for url in requests)
    assert not any(url.host == "news.google.com" for url in requests)


async def test_document_search_does_not_follow_redirect_outside_provider():
    hosts = []

    def serve(request):
        hosts.append(request.url.host)
        return httpx.Response(307, headers={"Location": "https://example.org/not-an-index"})

    result, metadata = await document_search(
        "¿Quién dirige el instituto?",
        "instituto director",
        "es",
        "current",
        httpx.MockTransport(serve),
    )
    assert not result and not metadata["providers"]
    assert "example.org" not in hosts


async def test_document_search_uses_reference_topic_for_encyclopedia():
    queries = []

    def serve(request):
        if request.url.host != "es.wikipedia.org":
            return httpx.Response(503)
        term = request.url.params.get("gsrsearch")
        queries.append(term)
        pages = []
        if term == "puente de Alcántara":
            pages = [
                {
                    "title": "Puente de Alcántara",
                    "fullurl": "https://es.wikipedia.org/wiki/Puente_de_Alcántara",
                    "extract": "El puente de Alcántara se inauguró en el siglo II.",
                }
            ]
        return httpx.Response(200, json={"query": {"pages": pages}})

    results, _ = await document_search(
        "¿En qué año se inauguró el puente de Alcántara?",
        "puente de Alcántara inauguración",
        "es",
        "reference",
        httpx.MockTransport(serve),
    )
    assert queries == ["puente de Alcántara"]
    assert results[0]["snippet"].endswith("siglo II.")


async def test_wikimedia_lookup_identifies_the_client_and_requests_compression():
    requests = []

    def serve(request):
        if request.url.host == "es.wikipedia.org":
            requests.append(request)
        return httpx.Response(200, json={"query": {"pages": []}})

    await document_search(
        "¿Dónde está el cabo de Creus?",
        "cabo de Creus ubicación",
        "es",
        "reference",
        httpx.MockTransport(serve),
    )
    assert requests
    for request in requests:
        assert request.headers["user-agent"].startswith("HeyRaspi/")
        assert "https://github.com/aritzgsc/Hey_Raspi" in request.headers["user-agent"]
        assert request.headers["accept-encoding"] == "gzip"
        assert request.headers["accept"] == "application/json"


def test_question_repeated_in_a_source_is_not_documentary_evidence():
    from heyraspi.brain.research import shortlist

    question = "¿En qué país se encuentra Puerto Nevado?"
    row = {
        "title": question,
        "passage": f"ANUNCIO {question} Puerto Nevado se encuentra en Chile.",
        "origin": "article",
        "url": "https://example.test/puerto-nevado",
    }
    assert [passage for passage, _ in shortlist(question, question, [row])] == [
        "Puerto Nevado se encuentra en Chile."
    ]


async def test_research_reads_wikipedia_and_answers_the_requested_event_year():
    from types import SimpleNamespace

    from heyraspi.brain.research import answer

    title = "Puente de los Olmos"
    wiki = "https://es.wikipedia.org/wiki/Puente_de_los_Olmos"
    vague = "https://example.test/turismo"
    candidates = [
        {"title": title, "url": vague, "snippet": f"El {title} es famoso en la región."},
        {"title": title, "url": wiki, "snippet": f"El {title} cruza el río.", "kind": "reference"},
    ]
    seen = []

    async def execute(identity, proposal):
        url = proposal.args["url"]
        seen.append(url)
        content = (
            "Construcción: 1901–1905\nInauguración: 12 de julio de 1906"
            if url == wiki
            else f"El {title} es famoso en la región."
        )
        return {
            "state": "APPLIED",
            "data": {"title": title, "content": content},
            "sources": [{"url": url}],
        }

    async def notify(*args, **kwargs):
        pass

    engine = SimpleNamespace(execute=execute, brain_mode="laya", model=None)
    agent = SimpleNamespace(engine=engine, notify=notify, announce=notify, record=lambda *a: None)
    session = SimpleNamespace(
        identity=None, request_id="test", routing={}, sources={"uno": vague, "dos": wiki}, steps=[]
    )
    text, state = await answer(
        agent,
        session,
        "¿En qué año se inauguró el puente de los Olmos?",
        SimpleNamespace(args={"search_mode": "reference"}),
        {"results": candidates},
        None,
    )
    assert seen[0] == wiki
    assert (state, session.routing["evidence_url"]) == ("APPLIED", wiki)
    assert "1906" in text and "1901" not in text


def test_a_relevant_title_is_considered_as_its_own_passage():
    from heyraspi.brain.research import shortlist

    title = "La estación de Valdora se inauguró en 1936"
    question = "¿En qué año se inauguró la estación de Valdora?"
    row = {
        "title": title,
        "passage": "La estación está en el centro de la ciudad.",
        "origin": "snippet",
        "url": "https://example.test/valdora",
    }
    assert any(passage == title for passage, _ in shortlist(question, question, [row]))


def test_a_matching_article_field_survives_repeated_entity_mentions():
    from heyraspi.brain.research import shortlist

    question = "¿Dónde desemboca el río Arán?"
    row = {
        "title": "Arán - Wikipedia",
        "url": "https://es.wikipedia.org/wiki/Aran",
        "origin": "article",
        "passage": "\n".join(
            [
                "¿Dónde desemboca el río Arán? - Recursos del artículo",
                "Un estudio analiza dónde desemboca el río Arán en invierno.",
                "Otro estudio relata dónde desemboca el río Arán en verano.",
                "Un mapa muestra dónde desemboca el río Arán durante el deshielo.",
                "Desembocadura: golfo de Bruna",
            ]
        ),
    }
    passages = [passage for passage, _ in shortlist(question, question, [row])]
    assert passages[0] == "Desembocadura: golfo de Bruna"
    assert not any("Recursos" in passage for passage in passages)


def test_a_matching_wikipedia_field_answers_with_the_value_and_source():
    from heyraspi.brain.research import fact_field_answer

    row = {
        "title": "Arán - Wikipedia, la enciclopedia libre",
        "url": "https://es.wikipedia.org/wiki/Aran",
        "publisher": "Wikipedia",
        "origin": "article",
        "passage": "Desembocadura: golfo de Bruna\nDesembocadura: 0 m",
    }
    question = "¿Dónde desemboca el río Arán?"
    assert fact_field_answer(question, [row]) == ("Desembocadura: golfo de Bruna", row)
    assert fact_field_answer("¿Dónde desemboca el río Miño?", [row]) is None
    assert (
        fact_field_answer(
            question, [{**row, "passage": row["passage"] + "\nDesembocadura: mar de Olma"}]
        )
        is None
    )


def test_research_links_authorship_to_the_work_instead_of_the_topic():
    from heyraspi.brain.research import shortlist

    question = "¿Quién escribió El Faro de Ceniza?"
    row = {
        "title": "El Faro de Ceniza",
        "url": "https://es.wikipedia.org/wiki/El_Faro_de_Ceniza",
        "origin": "article",
        "passage": (
            "Julián escribió que el castillo de El Faro de Ceniza está abandonado.\n"
            "El Faro de Ceniza es una novela de Alba Pardo."
        ),
    }
    assert [text for text, _ in shortlist(question, question, [row])] == [
        "El Faro de Ceniza es una novela de Alba Pardo."
    ]


def test_research_prefers_explanations_for_causal_questions():
    from heyraspi.brain.research import shortlist

    question = "¿Qué provoca las mareas de Bruna?"
    row = {
        "title": "Mareas de Bruna",
        "url": "https://es.wikipedia.org/wiki/Mareas_de_Bruna",
        "origin": "article",
        "passage": (
            "Las mareas de Bruna son un fenómeno habitual de esta costa.\n"
            "Las mareas de Bruna se deben a la atracción gravitatoria de su luna."
        ),
    }
    assert [text for text, _ in shortlist(question, question, [row])] == [
        "Las mareas de Bruna se deben a la atracción gravitatoria de su luna."
    ]


def test_biography_reads_identity_and_keeps_only_the_non_ended_marriage():
    from heyraspi.brain.research import biography_evidence

    row = {
        "title": "Celia Montes - Wikipedia, la enciclopedia libre",
        "url": "https://es.wikipedia.org/wiki/Celia_Montes",
        "origin": "article",
        "passage": (
            "Cónyuge: Juan Pérez (matr. 2000; div. 2012) | Raúl Díaz (matr. 2019)\n"
            "Celia Montes (Vigo, 1970) es una escritora y dramaturga española.\n"
            "Viaja a distintos países."
        ),
    }
    text, source = biography_evidence("¿Quién es Celia Montes?", [row])
    assert "escritora y dramaturga" in text and source is row
    text, source = biography_evidence("¿Quién es el marido de Celia Montes?", [row])
    assert text == "Raúl Díaz" and source is row
    assert biography_evidence("¿Quién es el marido de otra persona?", [row]) is None
    ended = {**row, "passage": row["passage"].replace("matr. 2019", "matr. 2019; div. 2025")}
    assert biography_evidence("¿Quién es el marido de Celia Montes?", [ended]) is None
