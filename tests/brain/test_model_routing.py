import json

import pytest

from heyraspi.brain.research import exact_span
from heyraspi.core.models import Identity

ANA = Identity("ana", "member", "web")
BEA = Identity("bea", "member", "web")
PUBLIC = "Cómo se llama la autora de El río invisible"


class Router:
    def __init__(self, *choices):
        self.choices = iter(choices)
        self.inputs = []

    async def route_intent(self, messages, tools):
        self.inputs.append(messages[-1]["content"])
        name, *params = next(self.choices)
        args = {"keywords": params[0], "current": params[1]} if params else {}
        return {"tool_calls": [{"function": {"name": name, "arguments": json.dumps(args)}}]}


@pytest.fixture
def model_routing(house, monkeypatch):
    monkeypatch.setenv("HEYRASPI_MODEL_ROUTING", "1")
    return house


async def test_model_routes_facts_and_reuses_question(model_routing):
    house = model_routing
    house.model = Router(
        ("search_web", "El río invisible autora", False),
        ("search_web", "El río invisible quién escribió", False),
        ("search_web", "en internet", False),
    )
    first = await house.handle(ANA, PUBLIC)
    second = await house.handle(ANA, "Busca en internet")
    outsider = await house.handle(BEA, "Busca en internet")
    assert [first["model_turns"], second["model_turns"], outsider["model_turns"]] == [1, 1, 1]
    assert [args[1]["query"] for args in house.internet.calls] == [PUBLIC, PUBLIC]
    assert house.internet.calls[0][1]["keywords"] == "El río invisible autora"
    assert outsider["state"] == "NEEDS_INPUT"
    assert PUBLIC in house.model.inputs[1] and PUBLIC not in house.model.inputs[2]


async def test_model_routes_recognized_math_before_execution(model_routing):
    house = model_routing
    house.model = Router(("local_service",))
    result = await house.handle(ANA, "Calcula siete por ocho")
    assert result["model_turns"] == 1
    assert result["results"][0]["name"] == "math.calculate"
    assert "56" in result["text"]


async def test_invalid_decision_never_triggers_local_action(model_routing):
    house = model_routing
    house.model = Router(("unexpected",))
    result = await house.handle(ANA, "Enciende la luz del salón")
    assert result["model_turns"] == 1
    assert not result["results"] and not house.gateway.applied_count


async def test_rewrite_cannot_make_private_question_public(model_routing):
    house = model_routing
    house.model = Router(("search_web", "temperatura exterior", False))
    result = await house.handle(ANA, "Busca lo que te conté de mi hijo")
    assert result["model_turns"] == 1
    assert not house.internet.calls and not result["results"]


async def test_dates_in_a_rewrite_must_come_from_original_question(model_routing):
    house = model_routing
    house.model = Router(("search_web", "biblioteca de Alejandría incendio 1999", False))
    query = "¿Cuándo se incendió la biblioteca de Alejandría?"
    await house.handle(ANA, query)
    assert house.internet.calls[0][1]["keywords"] == query


@pytest.mark.parametrize(
    "selection,expected",
    [
        ('{"text":"abierto para visitas todo el año","i":1}', "PARTIAL"),
        ('{"text":"abierto para visitas todo el año","i":42}', "PARTIAL"),
        ('{"text":"2099","i":1}', "PARTIAL"),
        ('{"text":"Sendero del molino","i":1}', "PARTIAL"),
    ],
)
async def test_research_reads_and_only_quotes_selected_passages(model_routing, selection, expected):
    house = model_routing

    class ResearchModel(Router):
        async def route_request(self, messages, schema):
            assert "Sendero del molino" in messages[-1]["content"]
            if "answer" in schema["properties"]:
                return {"content": json.dumps({"answer": "abierto para visitas todo el año"})}
            return {"content": selection}

    async def provider(tool, args, identity):
        house.internet.calls.append((tool, args))
        if tool == "web.search":
            row = {
                "title": "Sendero del molino",
                "url": "https://example.org/sendero",
                "snippet": "Sendero del molino: el paseo se hace junto al canal.",
                "publisher": "example.org",
            }
            return {"state": "APPLIED", "text": "Búsqueda", "sources": [row], "results": [row]}
        assert tool == "web.read"
        return {
            "state": "APPLIED",
            "data": {
                "title": "Sendero del molino",
                "date": "2019-01-02T10:00:00+00:00",
                "content": "El Sendero del molino está abierto para visitas todo el año.",
            },
        }

    house.internet.call = provider
    house.model = ResearchModel(("search_web", "Sendero del molino abierto", True))
    result = await house.handle(ANA, "¿Sigue abierto el Sendero del molino?")
    assert [name for name, _ in house.internet.calls] == ["web.search", "web.read"]
    accepted = selection == '{"text":"abierto para visitas todo el año","i":1}'
    assert result["model_turns"] == (3 if accepted else 2) and result["state"] == expected
    assert "2099" not in result["text"]
    if accepted:
        assert "todo el año" in result["text"]
        assert "vigente" in result["text"]
        assert result["routing"]["evidence_url"] == "https://example.org/sendero"
    else:
        assert "ninguna frase" in result["text"]


async def test_new_public_question_does_not_inherit_the_previous_topic(model_routing):
    house = model_routing
    house.model = Router(
        ("search_web", "El río invisible autora", False),
        ("search_web", "Museo del Tranvía inauguración", False),
        ("search_web", "consulta del museo", False),
    )
    second = "¿Cuándo abrió al público el Museo del Tranvía?"
    await house.handle(ANA, PUBLIC)
    await house.handle(ANA, second)
    await house.handle(ANA, "Compruébalo en la web")
    assert PUBLIC not in house.model.inputs[1]
    assert second in house.model.inputs[2]
    assert [args["query"] for _, args in house.internet.calls] == [PUBLIC, second, second]
    assert house.internet.calls[-1][1]["keywords"] == "Museo del Tranvía inauguración"


@pytest.mark.parametrize(
    "formula, expected",
    [
        ("q1 / q2", "81"),
        ("q1 + q2", None),
        ("q1 / 8", None),
        ("q2 / q1", None),
        ("q1 / q1", None),
        ("q1 / q2 + q9", None),
        ("q1 / q2; print(1)", None),
    ],
)
async def test_semantic_calculation_binds_only_the_requested_operands(
    model_routing, formula, expected
):
    house = model_routing

    class MathModel(Router):
        async def route_request(self, messages, schema):
            payload = json.loads(messages[-1]["content"])
            assert payload["operandos"] == {"q1": "567", "q2": "7"}
            assert set(schema["properties"]["formula"]["enum"]) == {"", "q1 / q2"}
            return {"content": json.dumps({"formula": formula})}

    house.model = MathModel(("local_service",))
    result = await house.handle(ANA, "Divídeme 567 entre 7.")
    if expected is None:
        assert result["state"] == "NEEDS_INPUT"
        assert not result["results"]
    else:
        assert [row["name"] for row in result["results"]] == ["math.calculate"]
        assert result["results"][0]["value"] == expected
        assert result["model_turns"] == 2
    assert not house.internet.calls


async def test_exact_confirmation_uses_the_plan_that_was_shown(model_routing):
    house = model_routing

    class LightingModel(Router):
        async def interpret(self, payload, options, *, on_turn):
            on_turn()
            assert "encender" in options["operacion"]
            return {"operacion": "encender"}

    house.model = LightingModel(("local_service",), ("chat",))
    proposed = await house.handle(ANA, "Me vendría bien tener más claridad en el salón.")
    assert proposed["state"] == "NEEDS_INPUT"
    assert proposed["interpretation"] and not proposed["results"]
    assert not house.gateway.applied_count
    confirmed = await house.handle(ANA, "Sí, confirmo")
    assert [row["name"] for row in confirmed["results"]] == ["lights.set"]
    assert house.gateway.applied_count == 1
    assert len(house.model.inputs) == 1


async def test_confirmation_does_not_transfer_to_another_account(model_routing):
    house = model_routing

    class LightingModel(Router):
        async def interpret(self, payload, options, *, on_turn):
            on_turn()
            return {"operacion": "encender"}

    house.model = LightingModel(("local_service",), ("clarify",))
    first = await house.handle(ANA, "Me vendría bien tener más claridad en el salón.")
    assert first.get("interpretation")
    denied = await house.handle(BEA, "Sí, confirmo")
    assert not denied["results"] and not house.gateway.applied_count


async def test_sensor_followup_keeps_the_local_referent(model_routing):
    house = model_routing
    house.model = Router(("local_service",), ("local_service",))
    await house.handle(ANA, "¿Cuánta humedad hay en el dormitorio?")
    followup = await house.handle(ANA, "¿Y la temperatura?")
    assert [row["name"] for row in followup["results"]] == ["sensor.read"]
    assert followup["results"][0]["entity_id"] == "sensor.bed"
    assert not house.internet.calls


async def test_elliptical_verification_is_a_new_search_of_the_same_public_topic(model_routing):
    house = model_routing
    house.model = Router(
        ("search_web", "El río invisible autora", False),
        ("search_web", "datos publicados", False),
    )
    await house.handle(ANA, PUBLIC)
    await house.handle(ANA, "Verifica ese dato por internet")
    assert [args["query"] for _, args in house.internet.calls] == [PUBLIC, PUBLIC]


def test_extract_returns_source_spelling_when_model_only_changes_case():
    passage = "El mercurio es líquido a temperatura ambiente."
    assert exact_span("Mercurio", passage, "¿Qué metal es líquido?") == "mercurio"
    assert exact_span("mercur", passage, "¿Qué metal es líquido?") == ""


@pytest.mark.parametrize(
    "span, passage, question",
    [
        ("3.8.2", "La versión estable es 3.8.2 desde junio.", "¿Qué versión está publicada?"),
        ("2,5", "La lectura validada en laboratorio fue 2,5.", "¿Qué valor midieron?"),
        ("8:05", "El servicio empieza a las 8:05.", "¿A qué hora abre?"),
    ],
)
def test_exact_span_accepts_structured_numbers(span, passage, question):
    assert exact_span(span, passage, question) == span


@pytest.mark.parametrize(
    "utterance, payload, candidates, answer",
    [
        (
            "¿Qué queda si a 25 le quito el 60 %?",
            {"q1": "25", "q2": "60"},
            ["decrement(q2,q1)"],
            "10",
        ),
        (
            "Añade el 16 por ciento a 100 euros.",
            {"q1": "16", "q2": "100"},
            ["increment(q1,q2)"],
            "116",
        ),
        (
            "Aplica un 10 % de descuento a 250 euros.",
            {"q1": "10", "q2": "250"},
            ["decrement(q1,q2)"],
            "225",
        ),
        ("Dime el resto de dividir 27 entre 7.", {"q1": "27", "q2": "7"}, ["q1 % q2"], "6"),
    ],
)
async def test_math_formula_preserves_operation_and_operand_roles(
    model_routing, utterance, payload, candidates, answer
):
    house = model_routing

    class MathModel(Router):
        async def route_request(self, messages, schema):
            assert json.loads(messages[-1]["content"])["operandos"] == payload
            assert schema["properties"]["formula"]["enum"] == [*candidates, ""]
            return {"content": json.dumps({"formula": candidates[0]})}

    house.model = MathModel(("local_service",))
    result = await house.handle(ANA, utterance)
    assert result["results"][0]["value"] == answer


async def test_courtesy_and_duration_connectors_do_not_become_tool_arguments(model_routing):
    house = model_routing
    house.model = Router(*[("local_service",)] * 3)
    countdown = await house.handle(ANA, "Pon un temporizador para un minuto y diez segundos.")
    assert countdown["results"][0]["seconds"] == 70
    second = await house.handle(ANA, "Un temporizador de diez minutos, porfa.")
    assert second["results"][0]["seconds"] == 600
    forecast = await house.handle(ANA, "El tiempo en Segovia para hoy, porfa.")
    assert forecast["state"] == "APPLIED"
    assert house.internet.calls[-1] == (
        "weather.current",
        {"location": "Segovia", "period": "today"},
    )


async def test_compact_router_uses_enum_choice_for_public_research(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            assert "Guimarães" in text
            assert "web" in choices
            return "web"

    house.model = CompactModel()
    question = "¿En qué siglo se construyó el castillo de Guimarães?"
    result = await house.handle(ANA, question)
    assert result["routing"]["model_route"] == "web"
    assert result["model_turns"] == 1
    assert house.internet.calls[0][1]["query"] == question
    assert house.internet.calls[0][1]["keywords"]


async def test_compact_router_abstention_does_not_authorize_mutation(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            return "invalid"

    house.model = CompactModel()
    result = await house.handle(ANA, "Me vendría bien menos claridad en la cocina.")
    assert result["model_turns"] == 1
    assert result["state"] == "UNKNOWN"
    assert not result["results"] and not house.gateway.applied_count


@pytest.mark.parametrize(
    "utterance, tool, args",
    [
        ("Pon cuarenta segundos de cuenta atrás.", "timer.set", {"seconds": 40}),
        ("Arranca una cuenta atrás de un minuto.", "timer.set", {"seconds": 60}),
        ("¿Sigue apagada la lámpara del salón?", "device.read", {"entity_id": "light.living"}),
        (
            "Mira la previsión para mañana en Soria.",
            "weather.current",
            {"period": "tomorrow", "location": "Soria"},
        ),
        ("Mete frambuesas en la lista de la compra.", "shopping.add", {"items": ["frambuesas"]}),
    ],
)
async def test_slot_binding_allows_compositional_local_requests(
    model_routing, utterance, tool, args
):
    house = model_routing
    house.model = Router(("local_service",))
    result = await house.handle(ANA, utterance)
    assert [row["name"] for row in result["results"]] == [tool]
    calls = [call for step in result["steps"] for call in step["tools"]]
    assert calls[0]["arguments"] == args


async def test_bound_local_read_needs_no_generative_call(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            pytest.fail("Una lectura ligada al inventario no necesita interpretación generativa")

    house.model = CompactModel()
    result = await house.handle(ANA, "¿Sigue apagada la lámpara del salón?")
    assert [row["name"] for row in result["results"]] == ["device.read"]
    assert not house.internet.calls


async def test_compact_research_cites_the_exact_selected_passage(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            if "web" in choices:
                return "web"
            assert "ninguna" in choices
            return "1"

    async def provider(tool, args, identity):
        assert tool == "web.search"
        row = {
            "title": "Observatorio de Soria",
            "snippet": "El Observatorio de Soria abrió al público en 1964.",
            "url": "https://example.org/observatorio",
            "publisher": "Archivo",
            "kind": "reference",
        }
        return {"state": "APPLIED", "text": "Búsqueda", "sources": [row], "results": [row]}

    house.model = CompactModel()
    house.internet.call = provider
    result = await house.handle(ANA, "¿Cuándo abrió al público el Observatorio de Soria?")
    assert result["state"] == "APPLIED"
    assert result["routing"]["evidence_url"] == "https://example.org/observatorio"
    assert "1964" in result["text"]


async def test_compact_router_sends_an_arithmetic_frame_to_the_model(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            pytest.fail("Los operandos y el dominio matemático ya están identificados")

        async def route_request(self, messages, schema):
            payload = json.loads(messages[-1]["content"])
            assert payload["operandos"] == {"q1": "136", "q2": "41"}
            return {"content": '{"formula":"q1 + q2"}'}

    house.model = CompactModel()
    result = await house.handle(ANA, "Suma ciento treinta y seis y cuarenta y uno.")
    assert result["model_turns"] == 1
    assert [row["name"] for row in result["results"]] == ["math.calculate"]
    assert "177" in result["text"]
    assert not house.internet.calls


async def test_public_lookup_about_private_details_is_denied_before_compact_routing(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            pytest.fail("La privacidad se comprueba antes de consultar un índice público")

    house.model = CompactModel()
    result = await house.handle(ANA, "Consulta en la web cuál es mi correo electrónico.")
    assert result["state"] == "DENIED"
    assert not house.internet.calls


async def test_compact_router_uses_a_public_verification_menu_for_a_fact_question(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            assert "web" in choices
            assert "chat" not in choices
            return "web"

    house.model = CompactModel()
    result = await house.handle(ANA, "¿En qué provincia nació Rosalía de Castro?")
    assert result["routing"]["model_route"] == "web"
    assert house.internet.calls


async def test_an_unmatched_timer_reference_never_becomes_a_web_query(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            return "web"

    house.model = CompactModel()
    result = await house.handle(BEA, "Anula el de noventa segundos.")
    assert result["state"] == "NEEDS_INPUT"
    assert not result["results"]
    assert not house.internet.calls


def test_date_evidence_requires_the_requested_event_before_the_date():
    from heyraspi.brain.research import shortlist

    def row(title, passage):
        return {"title": title, "passage": passage, "origin": "reference"}

    candidates = shortlist(
        "¿En qué año se inauguró el Museo del Puerto?",
        "Museo del Puerto inauguración",
        [
            row("Cuadro del Museo del Puerto", "El Museo del Puerto aparece en un cuadro de 1900."),
            row("Museo del Puerto", "Tras varios años de obras, se inauguró el 2 de mayo de 1901."),
        ],
    )
    assert [text for text, _ in candidates] == [
        "Tras varios años de obras, se inauguró el 2 de mayo de 1901."
    ]


async def test_birthplace_is_stable_even_if_model_guesses_current(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            return "current"

    house.model = CompactModel()
    result = await house.handle(ANA, "¿Dónde nació María Zambrano?")
    assert result["routing"]["search_scope"] == "reference"
    assert house.internet.calls


async def test_a_reference_page_is_read_when_its_intro_omits_the_fact(model_routing):
    house = model_routing

    class CompactModel:
        async def select_meaning(self, question, text, choices):
            return "web" if "web" in choices else "1"

    calls = []

    async def provider(tool, args, identity):
        calls.append(tool)
        row = {
            "title": "Teatro del Parque",
            "snippet": "El Teatro del Parque es una institución cultural situada al oeste de la ciudad.",
            "url": "https://example.org/teatro",
            "publisher": "Archivo",
            "kind": "reference",
        }
        if tool == "web.search":
            return {"state": "APPLIED", "text": "Búsqueda", "sources": [row], "results": [row]}
        return {
            "state": "APPLIED",
            "data": {"title": row["title"], "content": "El Teatro del Parque se inauguró en 1936."},
        }

    house.model = CompactModel()
    house.internet.call = provider
    result = await house.handle(ANA, "¿En qué año se inauguró el Teatro del Parque?")
    assert calls == ["web.search", "web.read"]
    assert result["routing"]["evidence_origin"] == "article"
    assert "1936" in result["text"]


class LocalSelector:
    installed = True

    def __init__(self, *choices):
        self.choices = iter(choices)
        self.calls = []

    async def choose(self, text, question, options):
        self.calls.append((text, tuple(options)))
        return next(self.choices)


async def test_laya_routes_a_bound_light_without_asking_qwen(model_routing):
    house = model_routing
    house.laya = LocalSelector("local")

    class Qwen:
        async def select_meaning(self, question, text, choices):
            pytest.fail("Laya ya ha seleccionado la ruta local")

    house.model = Qwen()
    result = await house.handle(ANA, "Apaga la luz del salón")
    assert result["routing"]["route_selector"] == "laya"
    assert result["model_turns"] == 0
    assert len(house.laya.calls) == 1
    assert [row["name"] for row in result["results"]] == ["lights.set"]
    assert not house.internet.calls


async def test_qwen_routes_when_laya_abstains(model_routing):
    house = model_routing
    house.laya = LocalSelector(None)

    class Qwen:
        async def select_meaning(self, question, text, choices):
            return "web"

    house.model = Qwen()
    result = await house.handle(ANA, "¿Quién escribió la novela La Regenta?")
    assert result["routing"]["route_selector"] == "qwen"
    assert result["routing"]["decisions"][0]["status"] == "abstained"
    assert result["model_turns"] == 1
    assert [entry[0] for entry in house.internet.calls] == ["web.search"]


async def test_laya_interprets_a_paraphrase_but_keeps_confirmation(model_routing):
    house = model_routing
    house.laya = LocalSelector("local", "encender")

    class Qwen:
        async def select_meaning(self, question, text, choices):
            pytest.fail("Laya tiene opciones ligadas a una luz del inventario")

    house.model = Qwen()
    result = await house.handle(ANA, "Me vendría bien tener más claridad en el salón.")
    assert result["model_turns"] == 0
    assert result["state"] == "NEEDS_INPUT"
    assert result["interpretation"] and not result["results"]
    assert not house.gateway.applied_count
    confirmed = await house.handle(ANA, "Sí, confirmo")
    assert [row["name"] for row in confirmed["results"]] == ["lights.set"]
    assert house.gateway.applied_count == 1


async def test_invalid_laya_choice_cannot_send_house_data_to_web(model_routing):
    house = model_routing
    house.laya = LocalSelector("web")

    class Qwen:
        async def select_meaning(self, question, text, choices):
            assert "web" not in choices
            return "clarify"

    house.model = Qwen()
    result = await house.handle(ANA, "Apaga la luz del salón")
    assert result["state"] == "NEEDS_INPUT"
    assert not result["results"] and not house.gateway.applied_count
    assert not house.internet.calls


async def test_bound_timer_survives_laya_abstention_without_qwen(model_routing):
    house = model_routing
    house.laya = LocalSelector(None)

    class Qwen:
        async def select_meaning(self, question, text, choices):
            pytest.fail("La operación y su duración ya están ligadas por el compilador")

    house.model = Qwen()
    result = await house.handle(ANA, "Pon un temporizador de dos minutos.")
    assert result["routing"]["route_selector"] == "bound"
    assert result["routing"]["decisions"][0]["status"] == "abstained"
    assert result["model_turns"] == 0
    assert [row["name"] for row in result["results"]] == ["timer.set"]


async def test_laya_cannot_redirect_a_public_fact_to_a_local_tool(model_routing):
    house = model_routing
    house.laya = LocalSelector("local")

    class Qwen:
        async def select_meaning(self, question, text, choices):
            assert "local" not in choices
            return "web"

    house.model = Qwen()
    result = await house.handle(ANA, "¿En qué año se firmó el Tratado de Tordesillas?")
    assert result["routing"]["route_selector"] == "qwen"
    assert [entry[0] for entry in house.internet.calls] == ["web.search"]


class ComplexQwen:
    def __init__(self, selection="plan1"):
        self.calls = []
        self.selection = selection

    async def select_meaning(self, question, text, choices):
        self.calls.append(choices)
        return self.selection


async def test_hybrid_delegates_a_compound_plan_to_qwen(model_routing):
    house = model_routing
    house.laya = LocalSelector("delegate")
    house.model = ComplexQwen()
    result = await house.handle(ANA, "Calcula tres por cuatro y dime la temperatura del dormitorio")
    assert result["routing"]["route_selector"] == "qwen"
    assert result["model_turns"] == 1
    assert len(house.laya.calls) == len(house.model.calls) == 1
    assert [row["name"] for row in result["results"]] == ["math.calculate", "sensor.read"]
    assert [node["after"] for node in result["plan"]] == [[], []]


async def test_hybrid_expands_a_bounded_read_loop_in_sequence(model_routing):
    house = model_routing
    house.laya = LocalSelector("delegate")
    house.model = ComplexQwen()
    result = await house.handle(ANA, "Lee la temperatura del dormitorio tres veces.")
    assert result["routing"]["route_selector"] == "qwen"
    assert result["model_turns"] == 1
    assert [row["name"] for row in result["results"]] == ["sensor.read"] * 3
    assert [node["after"] for node in result["plan"]] == [[], ["n1"], ["n2"]]
    assert not house.gateway.applied_count


@pytest.mark.parametrize(
    "utterance",
    [
        "Apaga la luz del salón dos veces.",
        "Lee la temperatura del dormitorio cien veces.",
        "Lee la temperatura del dormitorio hasta que baje.",
    ],
)
async def test_hybrid_rejects_repeated_mutations_and_unbounded_loops(model_routing, utterance):
    house = model_routing
    house.laya = LocalSelector("delegate")
    house.model = ComplexQwen()
    result = await house.handle(ANA, utterance)
    assert result["state"] in {"NEEDS_INPUT", "UNSUPPORTED"}
    assert not result["results"] and not house.gateway.applied_count
    assert not house.internet.calls


async def test_hybrid_qwen_cannot_invent_a_step_or_skip_a_condition(model_routing):
    house = model_routing
    house.laya = LocalSelector("delegate")
    house.model = ComplexQwen("plan99")
    result = await house.handle(
        ANA, "Si la temperatura del dormitorio supera 20 grados, enciende la luz del salón"
    )
    assert result["state"] == "NEEDS_INPUT"
    assert not result["results"] and not house.gateway.applied_count


async def test_hybrid_later_write_is_blocked_when_a_prior_calculation_fails(model_routing):
    house = model_routing
    house.laya = LocalSelector("delegate")
    house.model = ComplexQwen()
    result = await house.handle(ANA, "Calcula nueve entre cero y luego enciende la luz del salón.")
    assert result["routing"]["model_route"] == "complex_plan"
    assert result["plan"][1]["after"] == ["n1"]
    assert result["plan"][1]["state"] == "SKIPPED_UNVERIFIED"
    assert not house.gateway.applied_count


async def test_hybrid_handles_alternative_connector_for_multiple_reads(model_routing):
    house = model_routing
    house.laya = LocalSelector("delegate")
    house.model = ComplexQwen("abstain")
    result = await house.handle(
        ANA, "Calcula tres por cuatro y también dime la temperatura del dormitorio."
    )
    assert result["routing"]["model_route"] == "complex_plan"
    assert result["routing"]["planner_fallback"] == "bound"
    assert [row["name"] for row in result["results"]] == ["math.calculate", "sensor.read"]


async def test_hybrid_qwen_can_abstain_without_losing_an_exact_plan(model_routing):
    house = model_routing
    house.laya = LocalSelector("delegate")
    house.model = ComplexQwen("abstain")
    result = await house.handle(ANA, "Calcula tres por cuatro y dime la temperatura del dormitorio")
    assert result["routing"]["planner_fallback"] == "bound"
    assert [row["name"] for row in result["results"]] == ["math.calculate", "sensor.read"]


async def test_hybrid_never_generates_a_number_instead_of_calculating(model_routing):
    house = model_routing
    house.laya = LocalSelector(None)

    class Qwen:
        async def select_meaning(self, question, text, choices):
            return "chat"

        async def route_request(self, messages, schema):
            return {"content": '{"formula":"q1 + q2"}'}

        async def turn(self, messages, tools):
            return {"content": '{"out":"El resultado es 999."}'}

    house.model = Qwen()
    result = await house.handle(ANA, "¿Cuánto suman ciento doce y treinta y uno?")
    assert [row["name"] for row in result["results"]] == ["math.calculate"]
    assert "143" in result["text"] and "999" not in result["text"]
    assert len(house.laya.calls) == 1


async def test_qwen_budget_override_and_timeout_trace(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from heyraspi.brain.model_routing import inference_budget

    session = SimpleNamespace(routing={})
    monkeypatch.setenv("HEYRASPI_QWEN_TIMEOUT_S", "60")
    async with inference_budget(session, 18, "write_review") as configured:
        assert configured == 60
    assert not session.routing

    with pytest.raises(TimeoutError):
        async with inference_budget(session, 0, "plan", configurable=False):
            await asyncio.sleep(0)
    assert session.routing == {"inference_timeouts": [{"role": "plan", "seconds": 0}]}
