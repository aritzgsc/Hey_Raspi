import json
from pathlib import Path

import pytest

from heyraspi.core.agent import local_explanation_request, local_knowledge_query, progress_label
from heyraspi.core.engine import Engine
from heyraspi.core.knowledge import MAX_FILE_BYTES, index_project_knowledge, split_document
from heyraspi.core.models import Identity, PolicyError, Proposal
from heyraspi.gateway.simulated import SimulatedGateway
from heyraspi.integrations.internet import direct_question
from heyraspi.memory.store import Store


def test_project_glossary_is_searchable_for_raspberry_pi_and_esp32(tmp_path):
    root = Path(__file__).resolve().parents[1]
    store = Store(tmp_path / "project-glossary.sqlite")
    try:
        index_project_knowledge(store, root)
        raspberry = store.search_knowledge("Raspberry Pi familia ordenadores placa única")
        esp32 = store.search_knowledge("ESP32 Espressif microcontroladores")
        assert any(item["source"] == "docs/CONCEPTOS_TECNICOS.md" for item in raspberry)
        assert any(item["source"] == "docs/CONCEPTOS_TECNICOS.md" for item in esp32)
        assert any("single-board computers" in item["content"] for item in raspberry)
        assert any("Espressif Systems" in item["content"] for item in esp32)
    finally:
        store.close()


def test_split_document_uses_bounded_overlapping_chunks():
    text = ("Raspberry Pi local documentation. " * 120).strip()
    chunks = split_document(text)
    assert len(chunks) > 1
    assert all(0 < len(chunk) <= 1600 for chunk in chunks)
    assert chunks[0][-80:] in chunks[1]


def test_knowledge_index_is_local_searchable_and_incremental(tmp_path):
    root = tmp_path / "repo"
    docs = root / "docs"
    docs.mkdir(parents=True)
    source = docs / "raspberry.md"
    source.write_text(
        "# Raspberry Pi\n\nLa Raspberry Pi es un ordenador de placa única.",
        encoding="utf-8",
    )
    store = Store(tmp_path / "knowledge.sqlite")
    try:
        first = index_project_knowledge(store, root)
        assert first["files"] == 1 and first["changed_sources"] == 1
        results = store.search_knowledge("Raspberry Pi ordenador")
        assert results and results[0]["source"] == "docs/raspberry.md"
        assert "Raspberry Pi" in results[0]["title"]
        assert "ordenador de placa única" in results[0]["content"]
        second = index_project_knowledge(store, root)
        assert second["changed_sources"] == 0
        source.write_text(
            "# Raspberry Pi\n\nLa Raspberry Pi ejecuta aplicaciones locales.",
            encoding="utf-8",
        )
        third = index_project_knowledge(store, root)
        assert third["changed_sources"] == 1
        results = store.search_knowledge("aplicaciones locales")
        assert results and "aplicaciones locales" in results[0]["excerpt"].lower()
        assert "«" not in results[0]["excerpt"] and "»" not in results[0]["excerpt"]
        source.unlink()
        fourth = index_project_knowledge(store, root)
        assert fourth["removed_sources"] == 1
        assert store.search_knowledge("aplicaciones locales") == []
    finally:
        store.close()


def test_knowledge_excerpt_is_plain_text_for_exact_and_partial_matches(tmp_path):
    store = Store(tmp_path / "plain-excerpts.sqlite")
    local_content = "La Raspberry Pi ejecuta aplicaciones locales y permite automatizar tareas."
    mqtt_content = "MQTT permite intercambiar mensajes entre dispositivos conectados."
    try:
        store.replace_knowledge_source("docs/local.md", "Guía local", [local_content])
        store.replace_knowledge_source("docs/mqtt.md", "MQTT", [mqtt_content])

        exact = store.search_knowledge("aplicaciones locales")
        assert exact and exact[0]["match_mode"] == "all_terms"
        assert "aplicaciones locales" in exact[0]["excerpt"].casefold()
        assert "«" not in exact[0]["excerpt"] and "»" not in exact[0]["excerpt"]
        assert exact[0]["content"] == local_content

        partial = store.search_knowledge("aplicaciones mqtt")
        assert partial
        assert all(item["match_mode"] == "any_term" for item in partial)
        assert all("«" not in item["excerpt"] and "»" not in item["excerpt"] for item in partial)
    finally:
        store.close()


async def test_knowledge_search_uses_the_common_executor(tmp_path):
    store = Store(tmp_path / "knowledge-tool.sqlite")
    try:
        store.replace_knowledge_source(
            "docs/example.md",
            "Documento de prueba",
            ["El protocolo MQTT permite intercambiar mensajes entre clientes y un broker."],
        )
        engine = Engine(store, SimulatedGateway())
        result = await engine.execute(
            Identity("alice", "member", "web"),
            Proposal("knowledge.search", {"query": "protocolo MQTT broker"}),
        )
        assert result["state"] == "APPLIED"
        assert result["results"][0]["source"] == "docs/example.md"
        assert "broker" in result["results"][0]["content"]
        assert store.verify_audit()
    finally:
        store.close()


@pytest.mark.parametrize(
    "question",
    [
        "¿Cómo funciona un termómetro?",
        "¿Qué es MQTT?",
        "Define Raspberry Pi",
        "Explica qué es un sensor.",
    ],
)
async def test_local_reasoning_session_exposes_read_only_knowledge_and_public_web(
    tmp_path, question
):
    from heyraspi.core.agent import Agent

    store = Store(tmp_path / "local-reason.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        session = Agent(engine).new_session(
            Identity("alice", "member", "web"),
            question,
            "request-knowledge-001",
            local_reason=True,
        )
        names = {item["function"]["name"] for item in session.tools}
        assert names == {"knowledge__search", "web__search", "web__read"}
        assert set(session.names.values()) == {"knowledge.search", "web.search", "web.read"}
        system = session.messages[0]["content"]
        assert "consulta primero knowledge.search" in system
        assert "busca automáticamente" in system
        assert "No tienes herramientas de acción" in system
        assert not names & {"lights__set", "sensor__read", "memory__list", "calendar__agenda"}
    finally:
        store.close()


async def test_guest_cannot_search_shared_local_knowledge(tmp_path):
    store = Store(tmp_path / "guest-knowledge.sqlite")
    try:
        store.replace_knowledge_source(
            "docs/example.md",
            "Documento de prueba",
            ["El protocolo MQTT permite intercambiar mensajes."],
        )
        engine = Engine(store, SimulatedGateway())
        with pytest.raises(PolicyError):
            await engine.execute(
                Identity("guest", "guest", "web"),
                Proposal("knowledge.search", {"query": "protocolo MQTT"}),
            )
    finally:
        store.close()


def test_incomplete_knowledge_scan_does_not_prune_existing_sources(tmp_path, monkeypatch):
    from heyraspi.core import knowledge as knowledge_module

    root = tmp_path / "repo"
    docs = root / "docs"
    docs.mkdir(parents=True)
    (docs / "existing.md").write_text("# Existing\n\nPersistent local reference.", encoding="utf-8")
    store = Store(tmp_path / "partial.sqlite")
    try:
        index_project_knowledge(store, root)
        monkeypatch.setattr(knowledge_module, "MAX_FILES", 0)
        result = index_project_knowledge(store, root)
        assert result["removed_sources"] == 0
        assert store.search_knowledge("Persistent local reference")
    finally:
        store.close()


def test_guest_catalog_does_not_advertise_shared_knowledge(tmp_path):
    from heyraspi.core.catalog import catalog

    store = Store(tmp_path / "guest-catalog.sqlite")
    try:
        engine = Engine(store, SimulatedGateway())
        _, names = catalog(engine, Identity("guest", "guest", "web"))
        assert "knowledge.search" not in names.values()
    finally:
        store.close()


async def test_local_reasoning_executes_rag_before_the_first_qwen_turn(tmp_path):
    store = Store(tmp_path / "grounded-prefetch.sqlite")
    try:
        store.replace_knowledge_source(
            "docs/mqtt.md",
            "MQTT",
            [
                "MQTT es un protocolo ligero de mensajería publish/subscribe. "
                "Los clientes intercambian mensajes a través de un broker."
            ],
        )

        class Model:
            progressive_tools = False

            def __init__(self):
                self.first_messages = None

            async def turn(self, messages, tools):
                self.first_messages = list(messages)
                return {
                    "role": "assistant",
                    "content": json.dumps(
                        {"out": "MQTT es un protocolo de mensajería publish/subscribe."}
                    ),
                    "tool_calls": [],
                }

        engine = Engine(store, SimulatedGateway())
        engine.model = Model()
        agent = engine.agent
        identity = Identity("alice", "member", "web")
        session = agent.new_session(
            identity, "Explica qué es MQTT", "grounded-prefetch-001", local_reason=True
        )
        assert agent.queue_knowledge_prefetch(session, "Explica qué es MQTT")
        result = await agent.advance(session, None)

        assert result["state"] == "APPLIED"
        assert result["results"][0]["name"] == "knowledge.search"
        assert result["results"][0]["state"] == "APPLIED"
        assert result["results"][0]["results"][0]["source"] == "docs/mqtt.md"
        assert engine.model.first_messages[2]["role"] == "assistant"
        assert engine.model.first_messages[3]["role"] == "tool"
        assert "publish/subscribe" in engine.model.first_messages[3]["content"]
        assert store.verify_audit()
    finally:
        store.close()


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Explícame lo que es una Raspberry Pi en tres frases", "raspberry pi"),
        ("Me puedes explicar qué es una Raspberry Pi en tres frases, por favor", "raspberry pi"),
        ("Dime qué es una Raspberry Pi, por favor", "raspberry pi"),
        ("Oye Raspi, explícame qué es un ESP32", "esp32"),
        ("¿Cómo funciona un termómetro?", "termometro"),
        ("¿Para qué sirve MQTT?", "mqtt"),
        ("¿Qué significa MQTT?", "mqtt"),
        ("Define el protocolo MQTT brevemente", "protocolo mqtt"),
    ],
)
def test_local_knowledge_query_focuses_on_the_concept(question, expected):
    assert local_knowledge_query(question) == expected


def test_explain_me_requests_are_classified_as_stable_questions():
    assert direct_question("Explícame lo que es una Raspberry Pi en tres frases")
    assert direct_question("Explícame qué es un ESP32")
    assert direct_question("Oye Raspi, explícame qué es un ESP32")
    assert direct_question("Me puedes explicar qué es una Raspberry Pi")
    assert direct_question("Dime qué es una Raspberry Pi")
    assert direct_question("Define MQTT")
    assert local_explanation_request("Explícame lo que es una Raspberry Pi")
    assert local_explanation_request("Oye Raspi, explícame qué es un ESP32")
    assert local_explanation_request("Me puedes explicar qué es una Raspberry Pi")
    assert local_explanation_request("Dime qué es una Raspberry Pi")
    assert not local_explanation_request("Hola Raspi, ¿cómo estás?")


async def test_explain_me_uses_laya_and_prefetches_local_knowledge(tmp_path):
    store = Store(tmp_path / "explain-me.sqlite")
    try:
        store.replace_knowledge_source(
            "docs/raspberry.md",
            "Raspberry Pi",
            [
                "Una Raspberry Pi es un ordenador de placa única. "
                "Integra procesador, memoria y conectividad en una sola placa."
            ],
        )

        class Selector:
            installed = True

            async def choose(self, text, question, options):
                assert set(options) == {"reason", "research"}
                return "reason"

        class Model:
            progressive_tools = False

            def __init__(self):
                self.messages = None

            async def turn(self, messages, tools):
                self.messages = list(messages)
                return {
                    "role": "assistant",
                    "content": json.dumps(
                        {"out": "Una Raspberry Pi es un ordenador de placa única."}
                    ),
                    "tool_calls": [],
                }

        engine = Engine(store, SimulatedGateway())
        engine.laya = Selector()
        engine.model = Model()
        result = await engine.handle(
            Identity("alice", "member", "web"),
            "Explícame lo que es una Raspberry Pi en tres frases",
        )

        assert result["state"] == "APPLIED"
        assert result["selector"] == "Laya"
        assert result["results"][0]["name"] == "knowledge.search"
        assert result["results"][0]["results"][0]["source"] == "docs/raspberry.md"
        assert engine.model.messages[3]["role"] == "tool"
        assert "ordenador de placa única" in engine.model.messages[3]["content"]
    finally:
        store.close()


def test_local_reasoning_chat_does_not_prefetch_technical_knowledge(tmp_path):
    from heyraspi.core.agent import Agent

    store = Store(tmp_path / "chat-no-prefetch.sqlite")
    try:
        agent = Agent(Engine(store, SimulatedGateway()))
        session = agent.new_session(
            Identity("alice", "member", "web"),
            "Hola, ¿cómo estás?",
            "chat-no-prefetch-001",
            local_reason=True,
        )
        assert "knowledge.search" in session.names.values()
        assert set(session.names.values()) != {"knowledge.search"}
        assert not agent.queue_knowledge_prefetch(session, "Hola, ¿cómo estás?")
        assert session.remaining == []
    finally:
        store.close()


async def test_local_reasoning_refuses_to_generate_without_retrieved_evidence(tmp_path):
    store = Store(tmp_path / "no-grounding.sqlite")
    try:
        class Model:
            progressive_tools = False

            def __init__(self):
                self.calls = 0

            async def turn(self, messages, tools):
                self.calls += 1
                return {
                    "role": "assistant",
                    "content": json.dumps(
                        {"out": "Una Raspberry Pi es un procesador de última generación."}
                    ),
                    "tool_calls": [],
                }

        engine = Engine(store, SimulatedGateway())
        engine.model = Model()
        web_calls = []

        async def empty_partial_search(tool, arguments, identity):
            web_calls.append((tool, arguments))
            return {
                "state": "PARTIAL",
                "text": "La búsqueda no ha devuelto fuentes utilizables.",
                "results": [],
                "sources": [],
            }

        engine.internet.call = empty_partial_search
        agent = engine.agent
        identity = Identity("alice", "member", "web")
        question = "Explícame qué es una Raspberry Pi"
        session = agent.new_session(
            identity, question, "no-grounding-001", local_reason=True
        )
        assert agent.prepare_grounded_reasoning(session, question)
        result = await agent.advance(session, None)

        assert web_calls == [("web.search", {"query": "raspberry pi"})]
        assert result["state"] == "UNKNOWN"
        assert "No he encontrado evidencia suficiente" in result["out"]
        receipts = {item["name"]: item for item in result["results"]}
        assert receipts["knowledge.search"]["state"] == "UNKNOWN"
        assert receipts["web.search"]["state"] == "PARTIAL"
        assert receipts["web.search"]["results"] == []
        assert engine.model.calls == 0
    finally:
        store.close()


async def test_read_only_knowledge_search_after_web_results_needs_no_confirmation(tmp_path):
    store = Store(tmp_path / "knowledge-after-web.sqlite")
    try:
        store.replace_knowledge_source(
            "docs/mqtt.md",
            "MQTT",
            ["MQTT es un protocolo ligero de mensajería publish/subscribe."],
        )
        engine = Engine(store, SimulatedGateway())
        agent = engine.agent
        identity = Identity("alice", "member", "web")
        session = agent.new_session(
            identity, "Explica el protocolo MQTT", "knowledge-after-web-001"
        )
        assert session.names.get("knowledge__search") == "knowledge.search"
        session.external_round = 1
        session.decisions = 2
        call = {
            "id": "knowledge-after-web-call",
            "name": "knowledge.search",
            "arguments": {"query": "MQTT"},
        }
        session.remaining.append(call)

        pending = await agent.execute_calls(session, None)

        assert pending is None
        assert session.receipts[-1]["state"] == "APPLIED"
        assert session.receipts[-1]["results"][0]["source"] == "docs/mqtt.md"
        assert not session.cache
        assert store.verify_audit()
    finally:
        store.close()


def test_guest_can_use_public_web_but_not_shared_knowledge_documents(tmp_path):
    from heyraspi.core.agent import Agent

    store = Store(tmp_path / "guest-knowledge.sqlite")
    try:
        session = Agent(Engine(store, SimulatedGateway())).new_session(
            Identity("guest", "guest", "web"),
            "Explícame qué es MQTT",
            "guest-knowledge-001",
            local_reason=True,
        )
        assert set(session.names.values()) == {"web.search", "web.read"}
        assert {item["function"]["name"] for item in session.tools} == {
            "web__search", "web__read"
        }
        system = session.messages[0]["content"]
        assert "No tienes acceso a la documentación local compartida" in system
        assert "Busca automáticamente" in system
    finally:
        store.close()


def test_knowledge_index_skips_symlinks_and_oversized_files_without_pruning(tmp_path):
    root = tmp_path / "repo"
    docs = root / "docs"
    docs.mkdir(parents=True)
    guide = docs / "guide.md"
    guide.write_text(
        "# Guía local\n\nEsta guía contiene la frase retentionphrase para la prueba.",
        encoding="utf-8",
    )
    extra = tmp_path / "shared-knowledge"
    extra.mkdir()
    outside = tmp_path / "private.txt"
    outside.write_text("confidentialneedle must never be indexed", encoding="utf-8")
    linked = extra / "private-link.txt"
    outside_dir = tmp_path / "private-directory"
    outside_dir.mkdir()
    (outside_dir / "nested-secret.md").write_text(
        "directorysecretneedle must never be indexed", encoding="utf-8"
    )
    linked_dir = extra / "private-directory-link"
    try:
        linked.symlink_to(outside)
        linked_dir.symlink_to(outside_dir, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"El sistema no permite crear enlaces simbólicos: {exc}")
    oversized = extra / "oversized.md"
    oversized.write_bytes(b"x" * (MAX_FILE_BYTES + 1))

    store = Store(tmp_path / "safe-knowledge.sqlite")
    try:
        first = index_project_knowledge(store, root)
        assert first["files"] == 1
        assert store.search_knowledge("retentionphrase")

        guide.unlink()
        second = index_project_knowledge(store, root, extra)
        assert second["skipped"] == 2
        assert store.search_knowledge("retentionphrase")
        assert not store.search_knowledge("confidentialneedle")
        assert not store.search_knowledge("directorysecretneedle")

        linked.unlink()
        linked_dir.unlink()
        oversized.unlink()
        third = index_project_knowledge(store, root, extra)
        assert third["removed_sources"] == 1
        assert not store.search_knowledge("retentionphrase")
    finally:
        store.close()


def test_knowledge_search_keeps_short_technical_terms_and_marks_partial_matches(tmp_path):
    store = Store(tmp_path / "short-terms.sqlite")
    try:
        store.replace_knowledge_source(
            "docs/raspberry-pi.md",
            "Raspberry Pi",
            ["Raspberry Pi es un ordenador de placa única."],
        )
        store.replace_knowledge_source(
            "docs/raspberry-foundation.md",
            "Raspberry",
            ["Raspberry Foundation apoya la educación tecnológica."],
        )
        store.replace_knowledge_source(
            "docs/esp32.md",
            "ESP32",
            ["ESP32 es una familia de microcontroladores de Espressif."],
        )
        store.replace_knowledge_source(
            "docs/raspberry-pi-os.md",
            "Raspberry Pi OS",
            ["Raspberry Pi OS es un sistema operativo basado en Debian."],
        )
        store.replace_knowledge_source(
            "docs/raspberry-pi-5.md",
            "Raspberry Pi 5",
            ["Raspberry Pi 5 incluye un procesador de cuatro núcleos."],
        )

        exact = store.search_knowledge("Raspberry Pi")
        assert exact
        assert {item["source"] for item in exact} == {
            "docs/raspberry-pi.md",
            "docs/raspberry-pi-os.md",
            "docs/raspberry-pi-5.md",
        }
        assert all(item["match_mode"] == "all_terms" for item in exact)

        os_results = store.search_knowledge("Raspberry Pi OS")
        assert os_results
        assert {item["source"] for item in os_results} == {"docs/raspberry-pi-os.md"}

        model_results = store.search_knowledge("Raspberry Pi 5")
        assert model_results
        assert {item["source"] for item in model_results} == {"docs/raspberry-pi-5.md"}

        partial = store.search_knowledge("Raspberry MQTT")
        assert partial
        assert all(item["match_mode"] == "any_term" for item in partial)

        inflected = store.search_knowledge("ESP32 microcontrolador")
        assert inflected
        assert {item["source"] for item in inflected} == {"docs/esp32.md"}
        assert all(item["match_mode"] == "all_terms" for item in inflected)
    finally:
        store.close()


def test_partial_knowledge_matches_cannot_satisfy_grounded_reasoning(tmp_path):
    from heyraspi.core.agent import Agent

    store = Store(tmp_path / "partial-grounding.sqlite")
    try:
        agent = Agent(Engine(store, SimulatedGateway()))
        session = agent.new_session(
            Identity("alice", "member", "web"),
            "Explica qué es Raspberry Pi",
            "partial-grounding-001",
            local_reason=True,
        )
        session.grounding_required = True
        call = {
            "id": "partial-grounding-call",
            "name": "knowledge.search",
            "arguments": {"query": "raspberry pi"},
        }
        agent.record(
            session,
            call,
            {
                "state": "APPLIED",
                "results": [
                    {"source": "docs/raspberry.md", "content": "Raspberry is a foundation.", "match_mode": "any_term"}
                ],
            },
        )
        assert not session.grounding_satisfied

        agent.record(
            session,
            {**call, "id": "complete-grounding-call"},
            {
                "state": "APPLIED",
                "results": [
                    {"source": "docs/raspberry-pi.md", "content": "Raspberry Pi is a computer.", "match_mode": "all_terms"}
                ],
            },
        )
        assert session.grounding_satisfied
    finally:
        store.close()


def test_local_knowledge_search_has_clear_progress_label():
    assert progress_label([{"name": "knowledge.search"}]) == "Consultando la documentación local…"
    assert progress_label([{"name": "knowledge__search"}]) == "Consultando la documentación local…"


def test_knowledge_index_does_not_prune_after_directory_walk_error(tmp_path, monkeypatch):
    from pathlib import Path

    root = tmp_path / "repo"
    docs = root / "docs"
    docs.mkdir(parents=True)
    guide = docs / "guide.md"
    guide.write_text(
        "# Guía local\n\nEsta guía contiene la frase walkretentionneedle.",
        encoding="utf-8",
    )
    store = Store(tmp_path / "walk-errors.sqlite")
    try:
        first = index_project_knowledge(store, root)
        assert first["files"] == 1
        assert store.search_knowledge("walkretentionneedle")

        guide.unlink()
        original_walk = Path.walk

        def failing_walk(self, *args, **kwargs):
            if self == docs:
                on_error = kwargs.get("on_error")
                if on_error:
                    on_error(PermissionError("directorio no legible"))
                yield self, [], []
                return
            yield from original_walk(self, *args, **kwargs)

        monkeypatch.setattr(Path, "walk", failing_walk)
        second = index_project_knowledge(store, root)
        assert second["skipped"] == 1
        assert second["removed_sources"] == 0
        assert store.search_knowledge("walkretentionneedle")
    finally:
        store.close()
