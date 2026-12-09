"""Navegador real con datos y credenciales exclusivamente de prueba."""

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def navigate(page, section):
    if section == "Inicio":
        page.locator(".world-home").click()
        return
    atlas = page.locator(".world-atlas")
    if atlas.get_attribute("open") is None:
        atlas.locator("summary").click()
    atlas.get_by_role("link", name=section, exact=True).click()


def account_action(page, action):
    page.locator(".world-atlas summary").click()
    page.get_by_role("button", name=action, exact=True).click()


def check_remove_fixture(page, url):
    plan = page.request.get(url + "/api/v1/home/plan").json()
    fixtures = [
        {"entity_id": "fixture.qa_tv", "kind": "tv", "name": "Televisor Aritz", "simulate": True},
        {
            "entity_id": "fixture.qa_speaker",
            "kind": "speaker",
            "name": "Altavoz de prueba",
            "simulate": True,
        },
    ]
    plan["fixtures"].extend(fixtures)
    if not plan["rooms"]:
        plan["rooms"].append({"id": "salon", "name": "Salón", "x": 5, "y": 5})
    plan["placements"].append(
        {"entity_id": "fixture.qa_speaker", "room_id": plan["rooms"][0]["id"], "x": 50, "y": 50}
    )
    csrf = page.request.get(url + "/api/v1/me").json()["csrf"]
    response = page.request.put(
        url + "/api/v1/home/plan", data=plan, headers={"X-CSRF-Token": csrf}
    )
    assert response.ok, response.text()
    page.goto(url + "/#Dispositivos")
    page.reload()
    expect(page.locator(".room-collection summary").first).to_contain_text("Sin estancia")
    expect(page.locator(".room-collection[open]")).to_have_count(1)
    expect(page.locator('.room-collection[open][data-area="Sin estancia"]')).to_have_count(1)
    search = page.get_by_role("searchbox", name="Buscar dispositivo")
    search.fill("Altavoz de prueba")
    expect(page.get_by_role("heading", name="Altavoz de prueba")).to_be_visible()
    search.fill("")
    expect(page.locator(".room-collection[open]")).to_have_count(1)
    expect(page.get_by_role("heading", name="Altavoz de prueba")).to_be_hidden()
    tv = page.locator(".entity-card").filter(has_text="Televisor Aritz")
    tv.get_by_role("button", name="Eliminar equipo").click()
    prompt = page.get_by_role("dialog", name="¿Eliminar «Televisor Aritz»?")
    expect(prompt.get_by_role("button", name="Cancelar")).to_be_focused()
    prompt.get_by_role("button", name="Cancelar").click()
    expect(tv).to_be_visible()
    tv.get_by_role("button", name="Eliminar equipo").click()
    prompt.get_by_role("button", name="Eliminar equipo").click()
    expect(tv).to_have_count(0)
    card = page.locator(".entity-card").filter(has_text="Altavoz de prueba")
    expect(page.locator(".room-collection[open]")).to_have_count(0)
    page.locator(".room-collection").filter(has=card).locator("summary").click()
    card.get_by_role("button", name="Ver detalles").click()
    details = page.get_by_role("dialog", name="Altavoz de prueba", exact=True)
    details.get_by_role("button", name="Probar reproducción").click()
    expect(details).to_contain_text("Reproducción de prueba")
    page.keyboard.press("Escape")
    active_pin = page.locator(".model-pin").filter(has=page.locator('[data-marker-kind="speaker"]'))
    expect(active_pin).to_be_visible()
    active_pin.click()
    details.get_by_role("button", name="Pausar").click()
    expect(active_pin).to_be_hidden()
    details.get_by_role("button", name="Eliminar equipo").click()
    page.keyboard.press("Escape")
    expect(details).to_be_visible()
    details.get_by_role("button", name="Eliminar equipo").click()
    page.get_by_role("dialog", name="¿Eliminar «Altavoz de prueba»?").get_by_role(
        "button", name="Eliminar equipo"
    ).click()
    expect(page.get_by_role("heading", name="Dispositivos", exact=True)).to_be_visible()
    page.reload()
    expect(page.get_by_role("heading", name="Dispositivos", exact=True)).to_be_visible()
    expect(card).to_have_count(0)
    expect(tv).to_have_count(0)
    final = page.request.get(url + "/api/v1/home/plan").json()
    assert {f["entity_id"] for f in final["fixtures"]}.isdisjoint(
        {"fixture.qa_tv", "fixture.qa_speaker"}
    )


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    sys.path.insert(0, str(ROOT / "src"))
    from heyraspi.processes import ChildJob

    runtime = tempfile.TemporaryDirectory(prefix="heyraspi-e2e-")
    directory = Path(runtime.name)
    output = Path(os.getenv("HEYRASPI_E2E_OUTPUT", str(ROOT / "reports")))
    reports = output / "screenshots"
    reports.mkdir(parents=True, exist_ok=True)
    python = ROOT / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    env = {
        **os.environ,
        "HEYRASPI_DATA_DIR": str(directory),
        "PYTHONDONTWRITEBYTECODE": "1",
        "HEYRASPI_RESEARCH_WEIGHTS": "",
        "HEYRASPI_LLM_MODEL": "",
        "HEYRASPI_STT_MODEL": "",
    }
    log = (directory / "server.log").open("w", encoding="utf-8")
    server = subprocess.Popen(
        [str(python), "scripts/manage.py", "run", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=log,
        stderr=log,
        creationflags=0x08000000 if os.name == "nt" else 0,
    )
    job = ChildJob()
    job.add(server)
    url = "http://127.0.0.1:" + str(port)
    errors = []
    try:
        for _ in range(300):
            if server.poll() is not None:
                raise RuntimeError(f"El servidor de prueba terminó con código {server.returncode}")
            try:
                urllib.request.urlopen(url + "/api/v1/setup", timeout=0.5).read()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("El servidor de prueba no ha arrancado")
        token = (directory / "setup.token").read_text().strip()
        with sync_playwright() as p:
            options = {"headless": True, "args": ["--enable-unsafe-swiftshader"]}
            chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
            if chrome.exists():
                options["executable_path"] = str(chrome)
            browser = p.chromium.launch(**options)
            try:
                context = browser.new_context(
                    viewport={"width": 1440, "height": 1000}, reduced_motion="reduce"
                )
                page = context.new_page()
                page.set_default_timeout(12000)
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(url)
                page.wait_for_load_state("networkidle")
                page.get_by_label("Tu nombre", exact=True).fill("Aritz")
                page.get_by_label("Usuario", exact=True).fill("test_aritz")
                page.get_by_label("Contraseña", exact=True).fill("Disposable test password 42!")
                page.get_by_label("Clave del primer arranque").fill(token)
                page.screenshot(path=str(reports / "01-first-setup.png"), full_page=True)
                page.get_by_role("button", name="Crear mi cuenta", exact=True).click()
                expect(page.get_by_role("heading", name="Ajustes", exact=True)).to_be_visible()
                page.set_viewport_size({"width": 3440, "height": 1440})
                page.screenshot(
                    path=str(reports / "fullscreen-settings-before.png"), full_page=True
                )
                assert page.locator(".shell").evaluate(
                    "el => {const r=el.getBoundingClientRect();return Math.abs(r.left-(innerWidth-r.right))<5}"
                ), "Contenido descentrado en pantalla ancha"
                page.set_viewport_size({"width": 1440, "height": 1000})
                expect(page.locator("#toast")).to_be_hidden(timeout=8000)
                page.screenshot(path=str(reports / "taller.png"))
                navigate(page, "Inicio")
                expect(page.get_by_role("heading", name="Mi casa")).to_be_visible()
                expect(page.locator(".stage-source")).to_have_text("Casa de ejemplo")
                expect(page.locator(".model-viewport canvas")).to_be_visible()
                expect(page.locator("#toast")).to_be_hidden(timeout=8000)
                page.screenshot(path=str(reports / "maqueta-ejemplo.png"))
                page.emulate_media(reduced_motion="no-preference")
                page.get_by_role("button", name="Recorrer con Raspi").click()
                page.locator(".tour-map").get_by_role("button", name="Cocina").click()
                expect(page.locator("[data-tour-location]")).to_have_text("Cocina")
                dot = page.locator(".tour-map i")
                last_position = dot.get_attribute("style")
                page.keyboard.down("a")
                try:
                    expect(dot).not_to_have_attribute("style", last_position)
                finally:
                    page.keyboard.up("a")
                page.screenshot(path=str(reports / "recorrido.png"))
                page.keyboard.press("Escape")
                expect(page.locator(".tour-hud")).to_be_hidden()
                page.emulate_media(reduced_motion="reduce")
                navigate(page, "Conversación")
                expect(page.locator(".chat-banner")).to_be_visible()
                expect(
                    page.get_by_role("button", name="Hablar con Raspi", exact=True)
                ).to_be_visible()
                expect(page.get_by_role("button", name="Pide un resumen")).to_be_visible()
                navigate(page, "Inicio")
                page.get_by_role("button", name="Abrir conversación con Raspi").click()
                prompt = page.get_by_role("textbox", name="Tu mensaje")
                prompt.fill("¿Qué puedes hacer?")
                page.get_by_role("button", name="Enviar", exact=True).click()
                expect(page.get_by_role("log")).to_contain_text("¿Qué puedes hacer?")
                navigate(page, "Inicio")
                navigate(page, "Conexiones")
                search = page.get_by_role("searchbox", name="Buscar conexión")
                search.fill("meteo")
                expect(page.locator(".connection-card:visible")).to_have_count(1)
                page.get_by_role("button", name="Elegir proveedor del tiempo").click()
                provider = page.get_by_label("Proveedor del tiempo", exact=True)
                expect(provider).to_be_visible()
                provider.select_option("open_meteo")
                page.get_by_label("Latitud", exact=True).fill("43.26")
                page.get_by_label("Longitud", exact=True).fill("-2.93")
                page.get_by_role("button", name="Guardar ajustes de la casa").click()
                expect(page.get_by_text("Cambios guardados.", exact=True).first).to_be_visible()
                page.reload()
                expect(provider).to_have_value("open_meteo")
                page.go_back()
                expect(page.get_by_role("button", name="Consultar tiempo")).to_be_visible()
                page.get_by_role("button", name="Consultar tiempo").click()
                expect(page.get_by_label("Ciudad (opcional)")).to_be_visible()
                page.get_by_label("Cuándo").select_option("pasado mañana")
                page.get_by_label("Ciudad (opcional)").fill("Lisboa")
                page.route(
                    "**/api/v1/chat",
                    lambda route: route.fulfill(
                        json={"text": "Previsión de prueba", "state": "APPLIED"}
                    ),
                )
                page.get_by_role("button", name="Consultar previsión").click()
                expect(page.get_by_role("log")).to_contain_text(
                    "¿Qué tiempo hace pasado mañana en Lisboa?"
                )
                expect(page.get_by_role("log")).to_contain_text("Previsión de prueba")
                page.unroute("**/api/v1/chat")
                navigate(page, "Conexiones")
                page.get_by_role("button", name="Elegir tema").click()
                expect(page.get_by_label("Tema de las noticias")).to_be_visible()
                page.keyboard.press("Escape")
                page.get_by_role("button", name="Buscar en la web").click()
                page.get_by_label("Tu búsqueda").fill("arquitectura ARM")
                page.route(
                    "**/api/v1/chat",
                    lambda route: route.fulfill(
                        json={"text": "Resultado de prueba", "state": "APPLIED"}
                    ),
                )
                page.get_by_role("button", name="Buscar con Raspi").click()
                expect(page.get_by_role("log")).to_contain_text("Busca en la web: arquitectura ARM")
                expect(page.get_by_role("log")).to_contain_text("Resultado de prueba")
                page.unroute("**/api/v1/chat")
                navigate(page, "Dispositivos")
                page.get_by_role("button", name="Añadir módulo", exact=True).first.click()
                page.get_by_role("button", name="Continuar", exact=True).click()
                page.get_by_role("button", name="Identificar módulo", exact=True).click()
                page.get_by_label("Nombre", exact=True).fill("Escritorio")
                page.get_by_label("Habitación", exact=True).fill("Estudio")
                page.get_by_role("button", name="Continuar", exact=True).click()
                page.get_by_label("Confirmación", exact=True).select_option("2")
                page.screenshot(path=str(reports / "02-enrollment-permissions.png"), full_page=True)
                page.get_by_role("button", name="Continuar", exact=True).click()
                page.get_by_role("button", name="Probar y terminar", exact=True).click()
                room = page.locator('.room-collection[data-area="Estudio"]')
                expect(room.locator("summary")).to_be_visible()
                expect(page.locator(".room-collection[open]")).to_have_count(0)
                room.locator("summary").click()
                expect(page.get_by_role("heading", name="Luz del escritorio")).to_be_visible()
                page.screenshot(path=str(reports / "03-devices.png"), full_page=True)
                page.get_by_role("button", name="Encender", exact=True).click()
                expect(page.get_by_role("heading", name="Confirma la acción")).to_be_visible()
                page.get_by_role("button", name="Confirmar", exact=True).click()
                expect(page.get_by_text("Encendida", exact=True)).to_be_visible()
                navigate(page, "Inicio")
                page.get_by_role("button", name="Recorrer con Raspi").click()
                page.locator(".tour-map").get_by_role("button", name="Estudio").click()
                page.get_by_role("button", name="Mochila", exact=True).click()
                kit = page.get_by_role("dialog")

                def choose_tool(name):
                    kit.get_by_role("button", name=name, exact=True).click()

                def backpack():
                    choose_tool("Volver a la mochila")

                choose_tool("Revisar estancia")
                expect(kit.locator(".kit-survey")).to_contain_text("Luz del escritorio")
                backpack()
                choose_tool("Lista de la compra")
                kit.get_by_label("Producto").fill("Arroz")
                choose_tool("Apuntar")
                choose_tool("Tachar Arroz")
                expect(kit.get_by_text("Todo comprado.")).to_be_visible()
                backpack()
                choose_tool("Temporizador")
                kit.get_by_label("Minutos").fill("2")
                choose_tool("Iniciar")
                choose_tool("Cancelar")
                expect(kit.get_by_text("Sin temporizadores activos.")).to_be_visible()
                backpack()
                choose_tool("Ambientes de luz")
                kit.get_by_text("Guardar las luces como ambiente").click()
                kit.get_by_label("Nombre del ambiente").fill("Lectura")
                choose_tool("Guardar ambiente")
                choose_tool("Aplicar Lectura")
                expect(page.get_by_role("heading", name="Confirma la acción")).to_be_visible()
                page.get_by_role("button", name="Confirmar", exact=True).click()
                page.get_by_role("button", name="Mochila", exact=True).click()
                choose_tool("Localizar dispositivo")
                kit.get_by_role("searchbox").fill("escritorio")
                kit.get_by_role("button", name="Luz del escritorio · Estudio").click()
                expect(kit.get_by_role("heading", name="Luz del escritorio").first).to_be_visible()
                kit.locator('[data-do="close"]').click()
                for command, state in (("Apagar", "Apagada"), ("Encender", "Encendida")):
                    page.locator(".model-pin[title^='Luz del escritorio']").click()
                    page.locator("dialog[open]").get_by_role("button", name=command).click()
                    page.get_by_role("button", name="Confirmar", exact=True).click()
                    expect(
                        page.locator(".model-pin[title^='Luz del escritorio']")
                    ).to_have_attribute("aria-label", "Luz del escritorio · Estudio · " + state)
                    expect(page.locator(".tour-hud")).to_be_visible()
                navigate(page, "Conversación")
                page.get_by_placeholder("Escribe a Raspi…").fill("¿Qué temperatura hay?")
                page.get_by_role("button", name="Enviar", exact=True).click()
                expect(page.get_by_role("log")).to_contain_text("Lectura simulada")
                for theme in ("light", "dark"):
                    if page.locator("body").get_attribute("data-theme") != theme:
                        account_action(page, "Cambiar tema")
                    expect(page.locator("body")).to_have_attribute("data-theme", theme)
                    expect(page.get_by_role("heading", name="En esta petición")).to_be_visible()
                    assert page.locator(".voice-meter i").nth(12).bounding_box()["height"] > 15
                    expect(page.get_by_role("log")).to_contain_text("Lectura simulada")
                    page.screenshot(path=str(reports / ("voz-" + theme + ".png")))
                    navigate(page, "Inicio")
                    expect(page.locator(".voice-orb")).to_be_visible()
                    if theme == "light":
                        expect(page.locator("#toast")).to_be_hidden(timeout=8000)
                        page.screenshot(path=str(reports / "home-profile.png"))
                    navigate(page, "Conversación")
                page.screenshot(path=str(reports / "04-conversation.png"), full_page=True)

                # Respuesta de prueba para verificar la presentación y el escape del JSON.
                def agent_reply(route):
                    request_id = route.request.post_data_json["request_id"]
                    route.fulfill(
                        json={
                            "protocol": "raspi.agent.v1",
                            "request_id": request_id,
                            "out": "He consultado las dos herramientas.",
                            "text": "He consultado las dos herramientas.",
                            "tools": [],
                            "state": "APPLIED",
                            "steps": [
                                {
                                    "protocol": "raspi.agent.v1",
                                    "request_id": request_id,
                                    "out": "",
                                    "tools": [
                                        {
                                            "id": "demo",
                                            "name": "web.search",
                                            "arguments": {"query": "<script>dato externo</script>"},
                                        },
                                    ],
                                }
                            ],
                            "results": [
                                {"call_id": "demo", "name": "web.search", "state": "APPLIED"}
                            ],
                            "sources": [
                                {
                                    "title": "Informe de prueba",
                                    "publisher": "Fuente de prueba",
                                    "url": "https://example.org/informe",
                                }
                            ],
                        }
                    )

                # La siguiente pregunta puede empezar a escribirse mientras llega la respuesta.
                waiting = []
                page.route("**/api/v1/chat", lambda route: waiting.append(route))
                page.get_by_placeholder("Escribe a Raspi…").fill("Prueba visual del protocolo")
                page.get_by_role("button", name="Enviar", exact=True).click()
                draft = page.get_by_role("textbox", name="Tu mensaje")
                draft.fill("Mi siguiente pregunta")
                expect(page.locator("[data-progress]")).to_be_visible()
                assert len(waiting) == 1
                agent_reply(waiting.pop())
                expect(
                    page.get_by_text("He consultado las dos herramientas.", exact=True)
                ).to_be_visible()
                expect(draft).to_have_value("Mi siguiente pregunta")
                expect(draft).to_be_focused()
                draft.clear()
                expect(page.get_by_role("heading", name="Puedes probar")).to_be_visible()
                expect(page.get_by_text("Fuentes consultadas", exact=True)).to_be_visible()
                expect(
                    page.get_by_role("link", name="Fuente de prueba Informe de prueba")
                ).to_be_visible()
                reply = page.get_by_role("article").filter(
                    has_text="He consultado las dos herramientas."
                )
                reply.get_by_text("Ver herramientas y resultados", exact=True).click()
                expect(reply.locator(".agent-trace pre")).to_contain_text("web.search")
                expect(reply.locator(".agent-trace pre")).to_contain_text(
                    "<script>dato externo</script>"
                )
                page.screenshot(path=str(reports / "04b-agent-tools.png"), full_page=True)
                page.unroute("**/api/v1/chat")
                navigate(page, "Herramientas")
                timer_group = page.locator('.tool-drawer[data-group="Temporizadores"]')
                expect(timer_group.locator("summary").first).to_be_visible()
                expect(page.locator(".tool-drawer[open]")).to_have_count(0)
                timer_group.locator("summary").first.click()
                page.get_by_role("button", name="Retirar TEMPORIZADOR", exact=True).click()
                page.get_by_role("button", name="Instalar TEMPORIZADOR", exact=True).click()
                expect(
                    page.get_by_role("button", name="Retirar TEMPORIZADOR", exact=True)
                ).to_be_visible()
                button = page.get_by_role("button", name="Retirar TEMPORIZADOR", exact=True)
                assert button.evaluate(
                    "el => el.getBoundingClientRect().right <= el.closest('.card').getBoundingClientRect().right"
                )
                page.evaluate("window.scrollTo(0, 0)")
                expect(page.locator("#toast")).to_be_hidden(timeout=7000)
                page.screenshot(path=str(reports / "07-plugins.png"), full_page=True)
                navigate(page, "Inicio")
                canvas = page.get_by_role("button", name="Ver las estancias en mi plano")
                expect(canvas).to_be_visible()
                canvas.press("ArrowRight")
                canvas.press("Enter")
                expect(page.locator(".spatial-workspace canvas")).to_be_visible()
                page.get_by_role("button", name="Capas", exact=True).click()
                page.get_by_role("checkbox", name="Solo equipos activos").uncheck()
                page.get_by_role("checkbox", name="Luces").uncheck()
                page.keyboard.press("Escape")
                expect(page.locator(".model-pin:visible")).to_have_count(1)
                page.get_by_role("button", name="Planta", exact=True).click()
                expect(page.locator(".house-plan")).to_be_visible()
                page.get_by_role("button", name="Maqueta 3D", exact=True).click()
                navigate(page, "Inicio")
                model = page.get_by_role("button", name="Ver las estancias en mi plano")
                expect(model).to_be_visible()
                model.press("ArrowLeft")
                page.get_by_role("button", name="Actividad de casa y métricas", exact=True).click()
                bars = page.locator(".activity-bars button")
                expect(bars).to_have_count(7)
                bars.last.click()
                expect(page.locator(".day-detail")).to_contain_text("verificadas de")
                page.get_by_role("button", name="Control de luces").click()
                page.locator(".light-mixer select").first.select_option("off")
                page.get_by_role("button", name="Aplicar cambios").click()
                expect(page.get_by_role("heading", name="Confirma la acción")).to_be_visible()
                page.get_by_role("button", name="Cancelar", exact=True).click()
                expect(page.locator("#wizard")).to_be_hidden()
                page.get_by_role("button", name="Actividad de casa y métricas", exact=True).click()
                page.get_by_role("button", name="Mi agenda").click()
                page.get_by_label("Periodo", exact=True).select_option("date")
                expect(page.get_by_label("Fecha", exact=True)).to_be_visible()
                page.keyboard.press("Escape")
                page.screenshot(path=str(reports / "05-home-desktop.png"), full_page=True)

                navigate(page, "Plano")
                page.get_by_role("button", name="Editar plano", exact=True).click()
                expect(page.get_by_role("button", name="Editar plano", exact=True)).to_be_hidden()
                expect(page.get_by_label("Ajustar a cuadrícula", exact=True)).to_be_checked()
                page.get_by_role("button", name="＋ Añadir", exact=True).click()
                page.locator(".plan-object-menu").get_by_role(
                    "button", name="Medidas del terreno", exact=True
                ).click()
                page.get_by_label("Fondo del terreno (m)").fill("16")
                page.get_by_role("button", name="Aplicar escala").click()
                drawing = page.locator(".house-plan")
                expect(drawing).to_have_attribute("viewBox", "0 0 1000 800")
                bounds = drawing.bounding_box()
                x, y = bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2
                page.mouse.move(x, y)
                page.mouse.wheel(0, -180)
                expect(drawing).not_to_have_attribute("viewBox", "0 0 1000 800")
                zoomed = drawing.get_attribute("viewBox")
                page.mouse.down(button="middle")
                page.mouse.move(x + 45, y + 20, steps=4)
                page.mouse.up(button="middle")
                expect(drawing).not_to_have_attribute("viewBox", zoomed)
                page.get_by_role("button", name="Encuadrar planta").click()
                expect(drawing).to_have_attribute("viewBox", "0 0 1000 800")
                page.get_by_role("button", name="＋ Añadir", exact=True).click()
                page.locator(".plan-object-menu").get_by_role(
                    "button", name="Añadir estancia", exact=True
                ).click()
                page.get_by_label("Nombre de la estancia", exact=True).fill("Salón")
                page.get_by_role("button", name="Guardar estancia", exact=True).click()
                expect(page.locator(".resize-handle")).to_be_visible()
                page.get_by_role("button", name="Acciones", exact=True).click()
                page.locator(".plan-object-menu").get_by_role(
                    "button", name="Editar estancia", exact=True
                ).click()
                page.get_by_label("Ancho (m)", exact=True).fill("8")
                page.get_by_role("button", name="Guardar estancia", exact=True).click()
                page.get_by_role("button", name="Deshacer", exact=True).click()
                page.get_by_role("button", name="Acciones", exact=True).click()
                page.locator(".plan-object-menu").get_by_role(
                    "button", name="Editar estancia", exact=True
                ).click()
                expect(page.get_by_label("Ancho (m)", exact=True)).to_have_value("5.6")
                page.get_by_role("button", name="×", exact=True).click()
                handle = page.locator(".resize-handle")
                before = handle.bounding_box()
                page.mouse.move(
                    before["x"] + before["width"] / 2, before["y"] + before["height"] / 2
                )
                page.mouse.down()
                page.mouse.move(before["x"] + 50, before["y"] + 35, steps=5)
                page.mouse.up()
                page.get_by_role("button", name="Acciones", exact=True).click()
                page.locator(".plan-object-menu").get_by_role(
                    "button", name="Editar estancia", exact=True
                ).click()
                assert float(page.get_by_label("Ancho (m)", exact=True).input_value()) > 5.6
                page.get_by_role("button", name="×", exact=True).click()
                page.get_by_role("button", name="Deshacer", exact=True).click()
                page.get_by_role("button", name="Acciones", exact=True).click()
                page.locator(".plan-object-menu").get_by_role(
                    "button", name="Vincular panel", exact=True
                ).click()
                page.get_by_label("Nombre", exact=True).fill("Persiana del salón")
                page.get_by_label("Dirección del panel").fill("http://persiana.local/control")
                page.get_by_role("button", name="Aplicar al plano").click()
                expect(page.locator(".map-device[data-kind=cover]")).to_have_count(1)
                page.get_by_role("button", name="Construir y amueblar").click()
                studio = page.locator(".builder")
                studio.get_by_role("button", name="＋ Añadir").click()
                studio.get_by_label("Tipo de mueble").select_option(label="Salón y comedor")
                studio.get_by_role("button", name="Sofá", exact=True).click()
                studio.get_by_role("button", name="Colocar con medidas").click()
                studio.get_by_label("Desde la izquierda (m)").fill("2")
                studio.get_by_label("Desde arriba (m)").fill("1.5")
                studio.get_by_role("button", name="Aplicar medidas").click()
                expect(studio.locator(".draft-floor [data-piece]")).to_have_count(1)
                floor = studio.locator(".draft-floor")
                grip = studio.get_by_role("slider", name="Ancho de la pieza en metros")
                original_width = float(grip.get_attribute("aria-valuenow"))
                handle_box = grip.bounding_box()
                x = handle_box["x"] + handle_box["width"] / 2
                y = handle_box["y"] + handle_box["height"] / 2
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x + 32, y, steps=6)
                page.mouse.up()
                assert float(grip.get_attribute("aria-valuenow")) > original_width
                floor.press("z")
                floor.locator("[data-piece]").click()
                assert float(grip.get_attribute("aria-valuenow")) == original_width
                grip.press("ArrowRight")
                expect(grip).to_be_focused()
                page.keyboard.press("ArrowRight")
                assert (
                    abs(float(grip.get_attribute("aria-valuenow")) - original_width - 0.1) < 0.001
                )
                floor.press("z")
                floor.press("z")
                studio.locator(".draft-floor [data-piece]").click(button="right")
                page.get_by_role("button", name="Girar 90°", exact=True).click()
                studio.get_by_role("button", name="＋ Añadir").click()
                studio.get_by_role("button", name="Paredes", exact=True).click()
                studio.get_by_role("button", name="Pared", exact=True).click()
                floor = studio.locator(".draft-floor")

                def tap_floor(x, z):
                    point = floor.evaluate(
                        "(svg,p)=>{const a=new DOMPoint(...p).matrixTransform(svg.getScreenCTM());return [a.x,a.y]}",
                        [x, z],
                    )
                    page.mouse.click(*point)

                tap_floor(0.3, 0.3)
                tap_floor(2.3, 0.3)
                studio.get_by_role("button", name="Acciones", exact=True).click()
                page.get_by_role("button", name="Medidas y posición").click()
                assert abs(float(studio.get_by_label("Largo (m)").input_value()) - 2) < 0.05
                studio.get_by_role("button", name="Acciones", exact=True).click()
                page.get_by_role("button", name="Duplicar pieza").click()
                expect(studio.locator(".draft-floor [data-piece]")).to_have_count(3)
                studio.get_by_role("button", name="Acciones", exact=True).click()
                page.get_by_role("button", name="Retirar pieza", exact=True).click()
                floor.press("m")
                tap_floor(0.4, 0.4)
                tap_floor(1.4, 0.4)
                expect(floor.locator(".studio-tape text").first).to_have_text("1 m")
                floor.press("m")
                expect(floor.locator(".studio-tape")).to_have_count(0)
                studio.get_by_role("button", name="Vista 3D", exact=True).click()
                expect(studio.locator(".builder-preview canvas")).to_be_visible()
                expect(studio.locator(".draft-floor")).to_be_hidden()
                page.screenshot(path=str(reports / "constructor-metrico.png"))
                page.set_viewport_size({"width": 390, "height": 844})
                assert studio.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                studio.get_by_role("button", name="Dibujar", exact=True).click()
                page.set_viewport_size({"width": 844, "height": 390})
                assert studio.evaluate("""e => {
                    const rect = s => e.querySelector(s).getBoundingClientRect();
                    return rect('.drawing').height > 200 &&
                        rect('.studio-selection').bottom <= rect('.builder-footer').top + 1;
                }""")
                page.set_viewport_size({"width": 1440, "height": 1000})
                studio.get_by_role("button", name="＋ Añadir").click()
                studio.get_by_role("button", name="Dispositivos", exact=True).click()
                studio.get_by_label("Dispositivo para colocar").select_option(
                    label="Luz del escritorio"
                )
                tap_floor(1.2, 2.4)
                expect(
                    studio.locator(".draft-floor [data-device]").filter(
                        has=page.locator("title", has_text="Luz del escritorio")
                    )
                ).to_have_count(1)
                pin = studio.locator(".draft-floor [data-device]").filter(
                    has=page.locator("title", has_text="Luz del escritorio")
                )
                pin.click(button="right")
                page.get_by_role("button", name="Girar 90°", exact=True).click()
                expect(pin).to_have_attribute("transform", re.compile(r"rotate\(90\)"))
                assert studio.locator("xpath=ancestor::dialog").evaluate(
                    "d=>d.scrollHeight<=d.clientHeight+1"
                )
                studio.get_by_role("button", name="Volver al plano").click()
                page.screenshot(path=str(reports / "floorplan-editing.png"), full_page=True)
                page.get_by_role("button", name="Guardar plano", exact=True).click()
                page.reload()
                navigate(page, "Plano")
                expect(page.get_by_role("button", name="Salón", exact=True).first).to_be_visible()
                dimensions = page.evaluate("""async()=>{
                  const plan=await (await fetch('/api/v1/home/plan')).json();
                  const {buildHouse}=await import('/static/dollhouse.js');
                  const room=plan.rooms.find(r=>r.name==='Salón');
                  const floor=buildHouse(plan).hitFloors.find(f=>f.userData.room===room.id);
                  return [floor.scale.x,floor.scale.z,room.pieces.find(p=>p.kind==='sofa').angle];
                }""")
                assert all(
                    abs(v - w) < 0.001 for v, w in zip(dimensions, [5.6, 4.8, 90], strict=True)
                ), dimensions
                page.get_by_role("button", name="Planta", exact=True).click()
                expect(page.locator(".room-title").filter(has_text="Salón")).to_be_visible()
                page.get_by_role("button", name="Editar plano", exact=True).click()
                page.get_by_role("button", name="＋ Añadir", exact=True).click()
                page.locator(".plan-object-menu").get_by_role(
                    "button", name="Añadir estancia", exact=True
                ).click()
                page.get_by_label("Nombre de la estancia", exact=True).fill("Borrador descartado")
                page.get_by_role("button", name="Guardar estancia", exact=True).click()
                page.get_by_role("button", name="Descartar cambios", exact=True).click()
                expect(
                    page.locator(".room-title").filter(has_text="Borrador descartado")
                ).to_have_count(0)
                page.get_by_role("button", name="Maqueta 3D", exact=True).click()
                expect(page.locator(".spatial-workspace canvas")).to_be_visible()
                page.get_by_role("button", name="Capas", exact=True).click()
                page.get_by_role("checkbox", name="Solo equipos activos").uncheck()
                page.get_by_role("checkbox", name="Persianas").uncheck()
                page.keyboard.press("Escape")
                expect(page.get_by_role("button", name="Persiana del salón · Salón")).to_be_hidden()
                page.get_by_role("button", name="Capas", exact=True).click()
                page.get_by_role("checkbox", name="Persianas").check()
                page.keyboard.press("Escape")
                page.get_by_role("button", name="Persiana del salón · Salón").click()
                expect(page.locator("#wizard a")).to_have_attribute(
                    "href", "http://persiana.local/control"
                )
                page.keyboard.press("Escape")
                page.locator(".room-tabs").get_by_role("button", name="Salón", exact=True).click()
                page.get_by_role("button", name="Ubicar en maqueta", exact=True).click()
                page.locator("[data-pin-id]").filter(has_text="Sensor de escritorio").click()
                canvas = page.locator(".spatial-workspace canvas")
                with page.expect_response(
                    lambda r: "/home/plan/placement" in r.url and r.request.method == "PUT"
                ) as saved_pin:
                    canvas.press("Enter")
                assert saved_pin.value.ok, saved_pin.value.status
                page.screenshot(path=str(reports / "08-floorplan.png"), full_page=True)
                page.get_by_role("button", name="Archivos del plano").click()
                with page.expect_download() as download:
                    page.get_by_role("button", name="Descargar plano editable").click()
                data_file = output / "roundtrip.raspi.json"
                download.value.save_as(data_file)
                packet = json.loads(data_file.read_text(encoding="utf-8"))
                assert packet["format"] == "raspi.plano"
                page.locator("input[type=file]").set_input_files(str(data_file))
                page.get_by_role("button", name="Sustituir plano guardado").click()
                expect(page.locator(".stage-source")).to_have_text("Maqueta del plano")
                data_file.unlink()
                page.get_by_role("button", name="Archivos del plano").click()
                example_obj = b"o Suelo Cocina\nv 0 0 0\nv 5 0 0\nv 5 0 4\nv 0 0 4\nf 1 2 3 4\no Mesa de comedor\nv 1 0 1\nv 3 0 1\nv 3 0.8 2\nf -3 -2 -1"
                page.locator("input[type=file]").set_input_files(
                    {"name": "cocina.obj", "mimeType": "text/plain", "buffer": example_obj}
                )
                expect(page.locator("dialog output")).to_contain_text("1 estancias · 1 piezas")
                inferred = page.evaluate("""async () => {
                    const {objPlan} = await import('/static/plan-files.js');
                    function plate(name,x,z,w,d,y,h){
                      return ['o '+name, 'v '+x+' '+y+' '+z, 'v '+(x+w)+' '+y+' '+z,
                        'v '+(x+w)+' '+(y+h)+' '+(z+d), 'v '+x+' '+(y+h)+' '+(z+d),
                        'f -4 -3 -2 -1'].join('\\n');
                    }
                    const split = [plate('003',0,0,4,3,0,0),plate('004',4,0,5,3,0,0),
                      plate('Cama doble',1,1,2,1,0,.8),plate('Sofá',5,1,2,1,0,.8)];
                    const walls = [plate('Suelo Estudio',0,0,5,5,0,0),
                      plate('Pared 1',1,1,2,0,0,2.6),plate('Pared 2',1,1.15,2,0,0,2.6),
                      plate('Pared 3',1,2,2,0,0,2.6),plate('Pared 4',1,2,2,0,0,2.6),
                      plate('Pared 5',1,2.15,2,0,1.2,1.4)];
                    return [objPlan(split.join('\\n')).rooms.map(r=>[r.name,r.pieces.length]),
                      objPlan(walls.join('\\n')).rooms[0].pieces.map(p=>Math.round(p.depth*100))];
                }""")
                assert inferred == [[["Dormitorio", 1], ["Salón", 1]], [15, 5, 5]]

                page.keyboard.press("Escape")
                navigate(page, "Ajustes")
                page.get_by_role("button", name="Casa e Internet", exact=False).click()
                page.get_by_label("Nombre de tu casa", exact=True).fill("La casa de prueba")
                page.get_by_role("button", name="Guardar ajustes de la casa", exact=True).click()
                expect(page.get_by_text("Cambios guardados.", exact=True).first).to_be_visible()
                page.get_by_role("button", name="Mi perfil", exact=True).click()
                page.get_by_label("Acento", exact=True).select_option("blue")
                page.get_by_label("Detalle de las respuestas", exact=True).select_option("detailed")
                page.get_by_role("button", name="Guardar mis ajustes", exact=True).click()
                expect(page.get_by_text("Ajustes guardados.", exact=True)).to_be_visible()
                expect(page.locator("body")).to_have_attribute("data-accent", "blue")
                page.screenshot(path=str(reports / "09-settings.png"), full_page=True)
                page.get_by_role("button", name="Voz y audio", exact=False).click()
                expect(page.locator(".voice-choice")).to_have_count(4)
                expect(page.get_by_label("Reconocimiento de voz", exact=True)).to_be_visible()
                page.route(
                    "**/api/v1/voice/preview",
                    lambda route: route.fulfill(
                        status=200, content_type="application/json", body='{"state":"SPOKEN"}'
                    ),
                )
                page.locator('[data-voice-card="am_fenrir"]').click()
                expect(page.get_by_label("Idioma de reconocimiento", exact=True)).to_have_value(
                    "en"
                )
                expect(page.get_by_label("Voz", exact=True)).to_have_value("am_fenrir")
                expect(page.locator('[data-voice-card="am_fenrir"]')).to_have_attribute(
                    "aria-pressed", "true"
                )
                page.locator('[data-voice-card="davefx"]').click()
                expect(page.get_by_label("Idioma de reconocimiento", exact=True)).to_have_value(
                    "es"
                )
                page.screenshot(path=str(reports / "14-voice-gallery.png"), full_page=True)
                page.get_by_role("button", name="Personas y Telegram", exact=False).click()
                expect(page.get_by_text("Telegram, paso a paso", exact=True)).to_be_visible()
                page.screenshot(path=str(reports / "settings-people-desktop.png"), full_page=True)
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.screenshot(path=str(reports / "settings-people-mobile.png"), full_page=True)
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.get_by_role("button", name="Crear invitación").click()
                expect(page.get_by_label("Código para compartir")).to_be_visible()
                invite = page.get_by_label("Código para compartir").input_value()
                page.get_by_text("Crear una cuenta manualmente", exact=True).click()
                page.get_by_label("Usuario", exact=True).fill("test_member")
                page.get_by_label("Contraseña inicial", exact=True).fill(
                    "Disposable member password 42!"
                )
                page.get_by_label("Rol", exact=True).select_option("member")
                page.get_by_role("button", name="Añadir persona", exact=True).click()
                expect(page.get_by_text("Persona añadida.", exact=True)).to_be_visible()
                navigate(page, "Conexiones")
                expect(
                    page.get_by_role("heading", name="Google Calendar", exact=True)
                ).to_be_visible()
                page.screenshot(path=str(reports / "10-connections.png"), full_page=True)
                navigate(page, "Música")
                expect(
                    page.get_by_role("heading", name="Tu biblioteca.", exact=True)
                ).to_be_visible()
                page.locator("#music-file").set_input_files(ROOT / "tests/fixtures/light_on_es.wav")
                page.get_by_label("Nombre de la pista").fill("Audio de prueba")
                page.get_by_label("Artista", exact=True).fill("HEY RASPI")
                page.get_by_label("Etiquetas separadas por comas").fill("Pruebas, Voz")
                page.get_by_role("button", name="Guardar pista", exact=True).click()
                expect(
                    page.get_by_role("button", name="Reproducir", exact=False).first
                ).to_contain_text("Audio de prueba")
                page.get_by_label("Estilo", exact=True).select_option("Voz")
                expect(page.get_by_text("Audio de prueba", exact=True)).to_be_visible()
                page.get_by_label("Buscar pista", exact=True).fill("Sin coincidencias")
                expect(page.get_by_text("Ninguna pista coincide con el filtro.")).to_be_visible()
                page.get_by_label("Buscar pista", exact=True).clear()
                page.get_by_role("button", name="Guardar una playlist", exact=True).click()
                page.get_by_label("Nombre de la playlist").fill("Lista de estudio")
                page.get_by_label("Enlace de Spotify").fill(
                    "https://open.spotify.com/playlist/abcdefghijk12345678901?si=example"
                )
                page.get_by_role("button", name="Guardar playlist", exact=True).click()
                expect(page.get_by_role("link", name="Lista de estudio")).to_have_attribute(
                    "href", "https://open.spotify.com/playlist/abcdefghijk12345678901"
                )
                page.get_by_label("Emisora", exact=True).select_option("mellow-128")
                expect(page.locator("audio")).to_have_attribute(
                    "src", "https://stream.radioparadise.com/mellow-128"
                )
                page.route(
                    "https://open.spotify.com/embed/**",
                    lambda route: route.fulfill(body="<html></html>"),
                )
                page.get_by_role("button", name="Escuchar Lista de estudio en este panel").click()
                expect(page.get_by_title("Spotify · Lista de estudio")).to_have_attribute(
                    "src", "https://open.spotify.com/embed/playlist/abcdefghijk12345678901"
                )
                page.get_by_role("button", name="Cerrar reproductor").click()
                expect(page.locator("[data-spotify-player] iframe")).to_have_count(0)
                page.screenshot(path=str(reports / "11-music-desktop.png"), full_page=True)
                member = browser.new_context(viewport={"width": 390, "height": 844})
                try:
                    other = member.new_page()
                    other.on("pageerror", lambda e: errors.append(str(e)))
                    other.set_viewport_size({"width": 1280, "height": 840})
                    other.goto(url)
                    expect(other.get_by_role("heading", name="Entra en Raspi")).to_be_visible()
                    other.evaluate("document.fonts.ready")
                    other.screenshot(path=str(reports / "acceso.png"))
                    other.set_viewport_size({"width": 390, "height": 844})
                    other.get_by_role("button", name="Registrarme", exact=True).click()
                    other.get_by_label("Tu nombre", exact=True).fill("Nora")
                    other.get_by_label("Usuario", exact=True).fill("nora")
                    other.get_by_label("Contraseña", exact=True).fill(
                        "Disposable Nora password 42!"
                    )
                    other.get_by_label("Código de invitación").fill(invite)
                    other.screenshot(path=str(reports / "registro-movil.png"), full_page=True)
                    other.get_by_role("button", name="Crear mi cuenta", exact=True).click()
                    expect(other.get_by_role("button", name="Abrir mi perfil")).to_have_attribute(
                        "title", "Nora · Mi perfil"
                    )
                    other.get_by_role("button", name="Abrir mi perfil").click()
                    other.get_by_label("Nombre visible").fill("Nora del Río")
                    other.get_by_role("button", name="Guardar nombre").click()
                    expect(other.get_by_text("Nombre guardado.")).to_be_visible()
                    other.get_by_text("Cambiar contraseña", exact=True).click()
                    other.get_by_label("Contraseña actual", exact=True).fill(
                        "Disposable Nora password 42!"
                    )
                    other.get_by_label("Nueva contraseña", exact=True).fill("New Nora password 65!")
                    other.get_by_label("Repite la nueva contraseña", exact=True).fill(
                        "New Nora password 65!"
                    )
                    other.get_by_role("button", name="Guardar contraseña").click()
                    expect(
                        other.get_by_text("Contraseña actualizada.", exact=False)
                    ).to_be_visible()
                    account_action(other, "Salir")
                    other.get_by_label("Usuario", exact=True).fill("nora")
                    other.get_by_label("Contraseña", exact=True).fill("New Nora password 65!")
                    other.get_by_role("button", name="Entrar", exact=True).click()
                    expect(other.get_by_role("button", name="Abrir mi perfil")).to_have_attribute(
                        "title", "Nora del Río · Mi perfil"
                    )
                    account_action(other, "Salir")
                    other.get_by_label("Usuario", exact=True).fill("test_member")
                    other.get_by_label("Contraseña", exact=True).fill(
                        "Disposable member password 42!"
                    )
                    other.get_by_role("button", name="Entrar", exact=True).click()
                    navigate(other, "Música")
                    expect(other.get_by_role("heading", name="Mis playlists")).to_be_visible()
                    expect(other.get_by_role("link", name="Lista de estudio")).to_have_count(0)
                    expect(other.locator("body")).to_have_attribute("data-accent", "mint")
                    assert other.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    other.screenshot(path=str(reports / "12-music-mobile.png"), full_page=True)
                    navigate(other, "Ajustes")
                    expect(
                        other.get_by_role("heading", name="Mi perfil", exact=True)
                    ).to_be_visible()
                    expect(other.get_by_role("button", name="Casa e Internet")).to_have_count(0)
                    other.screenshot(path=str(reports / "13-settings-mobile.png"), full_page=True)
                finally:
                    member.close()
                page.get_by_role("button", name="Quitar Lista de estudio", exact=True).click()
                expect(page.get_by_role("link", name="Lista de estudio")).to_have_count(0)
                navigate(page, "Inicio")

                page.set_viewport_size({"width": 390, "height": 844})
                navigate(page, "Ajustes")
                expect(page.get_by_role("heading", name="Ajustes", exact=True)).to_be_visible()
                navigate(page, "Inicio")
                expect(page.locator(".world-home-scene canvas")).to_be_visible()
                expect(page.get_by_role("button", name="Abrir ajustes", exact=True)).to_be_visible()
                expect(
                    page.get_by_role("button", name="Abrir mi perfil", exact=True)
                ).to_be_visible()
                page.get_by_role("button", name="Actividad de casa y métricas", exact=True).click()
                expect(page.locator(".activity-shelf")).to_be_visible()
                page.get_by_role("button", name="Mochila de Raspi", exact=True).click()
                expect(page.get_by_role("button", name="Lista de la compra")).to_be_visible()
                page.keyboard.press("Escape")
                page.get_by_role("button", name="Recorrer con Raspi").click()
                page.locator(".tour-map").get_by_role("button", name="Estudio").click()
                expect(page.locator("[data-tour-location]")).to_have_text("Estudio")
                expect(page.locator("#toast")).to_have_css("pointer-events", "none")
                stick = page.locator(".tour-stick")
                expect(stick).to_be_visible()
                bounds = stick.bounding_box()
                x, y = bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2
                previous = page.locator(".tour-map i").get_attribute("style")
                page.mouse.move(x, y)
                page.mouse.down()
                try:
                    page.mouse.move(x + 22, y + 7)
                    expect(page.locator(".tour-map i")).not_to_have_attribute("style", previous)
                finally:
                    page.mouse.up()
                page.get_by_role("button", name="Salir del recorrido").click()
                expect(page.locator("#toast")).to_be_hidden(timeout=8000)
                page.keyboard.press("Escape")
                assert page.evaluate("document.documentElement.scrollHeight <= innerHeight+1")
                page.locator("#main").focus()
                page.screenshot(path=str(reports / "06-home-mobile.png"), full_page=True)
                touch = context.new_cdp_session(page)
                touch.send(
                    "Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 2}
                )

                def fingers(phase, *points):
                    touch.send(
                        "Input.dispatchTouchEvent",
                        {
                            "type": phase,
                            "touchPoints": [
                                {"x": x, "y": y, "id": i} for i, (x, y) in enumerate(points)
                            ],
                        },
                    )

                def tap(target):
                    rect = target.bounding_box()
                    fingers(
                        "touchStart",
                        (rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2),
                    )
                    fingers("touchEnd")

                label = page.locator(".world-room").first
                before = label.get_attribute("style")
                fingers("touchStart", (120, 260), (230, 260))
                fingers("touchMove", (108, 260), (242, 260))
                fingers("touchEnd")
                expect(label).not_to_have_attribute("style", before)
                navigate(page, "Inicio")
                tap(page.get_by_role("button", name="Recorrer con Raspi"))
                tap(page.locator(".tour-map").get_by_role("button", name="Salón"))
                expect(page.locator("[data-tour-location]")).to_have_text("Salón")
                page.locator(".tour-info [data-nearby]").click()
                expect(page.locator("dialog[open]")).to_contain_text("Persiana del salón")
                page.keyboard.press("Escape")
                page.get_by_role("button", name="Salir del recorrido").click()
                page.locator(".world-room").filter(has_text="Salón").click()
                expect(page.locator("dialog[open] .world-room-sheet")).to_be_visible()
                expect(page.locator("dialog[open]")).to_contain_text("Persiana del salón")
                page.keyboard.press("Escape")
                navigate(page, "Inicio")
                grip = page.get_by_role(
                    "button", name="Abrir conversación con Raspi"
                ).bounding_box()
                x, y = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
                fingers("touchStart", (x, y))
                fingers("touchMove", (x, y - 30))
                fingers("touchMove", (x, y - 65))
                fingers("touchEnd")
                touch.send("Emulation.setTouchEmulationEnabled", {"enabled": False})
                touch.detach()
                expect(
                    page.get_by_role("heading", name="Habla con Raspi", exact=True)
                ).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                    "Desbordamiento horizontal"
                )
                navigate(page, "Conversación")
                expect(
                    page.get_by_role("heading", name="Habla con Raspi", exact=True)
                ).to_be_visible()
                expect(
                    page.get_by_role("button", name="Hablar con Raspi", exact=True)
                ).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert page.locator(".chat-composer").evaluate(
                    "(el) => el.getBoundingClientRect().bottom < innerHeight - 66"
                )
                expect(page.locator("#toast")).to_be_hidden(timeout=7000)
                page.screenshot(path=str(reports / "07-conversation-mobile.png"), full_page=True)
                account_action(page, "Salir")
                expect(page.get_by_role("button", name="Entrar", exact=True)).to_be_visible()
                page.get_by_label("Usuario", exact=True).fill("test_aritz")
                page.get_by_label("Contraseña", exact=True).fill("Disposable test password 42!")
                page.get_by_role("button", name="Entrar", exact=True).click()
                expect(page.get_by_role("link", name="Inicio", exact=True).first).to_be_visible()
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.keyboard.press("Control+k")
                page.get_by_label("Buscar sección", exact=True).fill("microfono")
                page.get_by_label("Buscar sección", exact=True).press("Enter")
                expect(page.get_by_label("Reconocimiento de voz", exact=True)).to_be_visible()
                page.keyboard.press("Control+k")
                page.get_by_label("Buscar sección", exact=True).fill("dispos")
                page.locator("#wizard").get_by_role(
                    "button", name="Dispositivos", exact=True
                ).click()
                page.get_by_label("Buscar dispositivo", exact=True).fill("sin-coincidencia")
                expect(
                    page.get_by_role("heading", name="No hay coincidencias", exact=True)
                ).to_be_visible()
                page.get_by_label("Buscar dispositivo", exact=True).fill("escritorio")
                page.get_by_role("button", name="Ver detalles", exact=False).first.click()
                expect(page.locator("#wizard")).to_be_visible()
                page.keyboard.press("Escape")
                navigate(page, "Herramientas")
                expect(page.locator(".timer-studio summary")).to_be_visible()
                expect(page.locator('[data-minutes="5"]')).to_be_hidden()
                page.get_by_role("button", name="Temporizadores", exact=True).click()
                page.locator('[data-minutes="5"]').click()
                expect(page.locator(".timer-item")).to_have_count(1)
                page.locator(".timer-item").get_by_role(
                    "button", name="Cancelar", exact=True
                ).click()
                expect(page.locator(".timer-item")).to_have_count(0)
                page.get_by_role("button", name="Todo", exact=True).click()
                page.get_by_label("Buscar herramienta", exact=True).fill("sensor")
                expect(page.locator(".tool-card")).to_have_count(1)
                expect(page.get_by_role("heading", name="Lectura de sensores")).to_be_visible()
                page.get_by_role("button", name="Abrir mochila").click()
                expect(page.get_by_role("heading", name="Mochila de Raspi")).to_be_visible()
                page.keyboard.press("Escape")
                navigate(page, "Conversación")
                lookups = []

                def lookup_reply(route):
                    lookups.append(route.request.post_data_json["text"])
                    result = {
                        "protocol": "raspi.agent.v1",
                        "out": "¿Te refieres a EJIE?"
                        if len(lookups) == 1
                        else "Persona de prueba figura como directora.",
                        "state": "NEEDS_INPUT" if len(lookups) == 1 else "APPLIED",
                        "tools": [],
                        "results": [
                            {
                                "name": "web.search",
                                "query_resolution": {"suggested": "EJIE"},
                                "retrieved_at": "2026-11-09T12:00:00+01:00",
                            }
                        ],
                        "sources": [
                            {"title": "Directorio de prueba", "url": "https://example.org/test"}
                        ],
                    }
                    result["text"] = result["out"]
                    route.fulfill(
                        status=200, content_type="application/json", body=json.dumps(result)
                    )

                page.route("**/api/v1/chat", lookup_reply)
                page.get_by_label("Tu mensaje", exact=True).fill("¿Quién es el director de EGIE?")
                page.get_by_role("button", name="Enviar", exact=True).click()
                page.get_by_role("button", name="Sí, me refiero a EJIE", exact=True).click()
                expect(
                    page.get_by_text("Persona de prueba figura como directora.", exact=True)
                ).to_be_visible()
                assert lookups[-1] == "¿Quién es el director de EJIE?"
                expect(page.locator(".lookup-provenance").last).to_contain_text(
                    "Consultado en esta petición"
                )
                page.unroute("**/api/v1/chat", lookup_reply)
                for section in [
                    "Inicio",
                    "Plano",
                    "Conversación",
                    "Dispositivos",
                    "Herramientas",
                    "Memoria",
                    "Actividad",
                    "Conexiones",
                    "Música",
                    "Cámara",
                    "Sistema",
                    "Ajustes",
                ]:
                    page.set_viewport_size({"width": 1440, "height": 1000})
                    navigate(page, section)
                    if section not in {"Inicio", "Conversación"}:
                        expect(page.locator(".view-hero")).to_be_visible()
                    expect(page.locator("main h1")).to_have_count(1)
                    if section == "Sistema":
                        page.get_by_role("button", name="RAM", exact=True).click()
                        expect(page.locator(".host-plot")).to_have_attribute(
                            "aria-label", re.compile("memoria")
                        )
                        page.get_by_role("button", name="1 min", exact=True).click()
                        expect(page.locator(".host-plot")).to_have_attribute(
                            "aria-label", re.compile("último minuto")
                        )
                        page.get_by_role("button", name="6 h", exact=True).click()
                        expect(page.locator(".command-columns button")).to_have_count(6)
                        expect(page.locator(".order-legend")).to_contain_text("Incidencias")
                        assert page.locator(".command-columns i").evaluate_all(
                            "bars => bars.some(bar => bar.getBoundingClientRect().height > 2)"
                        )
                        page.locator(".command-columns button").last.click()
                        expect(page.locator("[data-hour-detail]")).to_contain_text("aplicadas")
                        page.get_by_role("button", name="Pausar lecturas").click()
                        expect(page.get_by_role("button", name="Reanudar lecturas")).to_be_visible()
                        expect(page.get_by_role("heading", name="Tiempo de voz")).to_be_visible()
                    if section in {"Música", "Herramientas"}:
                        picker = page.locator(".section-picker")
                        picker.get_by_role(
                            "button", name="Radio" if section == "Música" else "Catálogo"
                        ).click()
                        expect(
                            page.locator(
                                ".library-panel" if section == "Música" else ".timer-studio"
                            )
                        ).to_be_hidden()
                        picker.get_by_role("button", name="Todo").click()
                    if section == "Memoria":
                        page.get_by_label("Guardar una preferencia").fill(
                            "Prefiero música acústica"
                        )
                        page.get_by_role("button", name="Guardar en mi memoria").click()
                        page.get_by_label("Buscar en mi memoria").fill("acustica")
                        expect(page.locator(".memory-note:visible")).to_have_count(1)
                    expect(page.locator("#toast")).to_be_hidden(timeout=7000)
                    page.screenshot(
                        path=str(reports / ("all-" + section + "-desktop.png")), full_page=True
                    )
                    for width, height in [
                        (820, 1180),
                        (1024, 768),
                        (1920, 1080),
                        (2560, 1440),
                        (3440, 1440),
                    ]:
                        page.set_viewport_size({"width": width, "height": height})
                        assert page.evaluate(
                            "document.documentElement.scrollWidth <= innerWidth"
                        ), (section, width)
                        if width >= 1920:
                            assert page.locator(".shell").evaluate(
                                "el => {const r=el.getBoundingClientRect();return Math.abs(r.left-(innerWidth-r.right))<5}"
                            ), (section, width)
                        if section == "Música":
                            assert page.locator(".spotify-speaker").evaluate(
                                "el => {const a=el.firstElementChild.getBoundingClientRect(),b=el.lastElementChild.getBoundingClientRect();return a.right<=b.left+1 || a.bottom<=b.top+1}"
                            ), (section, width)
                        if width in (1920, 3440):
                            page.screenshot(
                                path=str(reports / ("all-" + section + "-" + str(width) + ".png")),
                                full_page=True,
                            )
                    page.set_viewport_size({"width": 390, "height": 844})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                        section
                    )
                    page.screenshot(
                        path=str(reports / ("all-" + section + "-mobile.png")), full_page=True
                    )
                page.set_viewport_size({"width": 1440, "height": 1000})
                page.route(
                    "**/api/v1/memory",
                    lambda route: route.fulfill(
                        json=[{"id": 1, "text": "https://example.org/" + "articulo" * 45}]
                    ),
                )
                navigate(page, "Memoria")
                note = page.locator(".memory-note p")
                expect(note).to_be_visible()
                for width in (320, 390, 820, 1280):
                    page.set_viewport_size({"width": width, "height": 740})
                    assert note.evaluate("el => el.scrollWidth <= el.clientWidth"), width
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                        width
                    )
                page.unroute("**/api/v1/memory")
                fallback = browser.new_context(storage_state=context.storage_state())
                try:
                    fallback.add_init_script("""const original=HTMLCanvasElement.prototype.getContext;
                      HTMLCanvasElement.prototype.getContext=function(type,...args){
                        return type.startsWith('webgl') ? null : original.call(this,type,...args);
                      };""")
                    flat = fallback.new_page()
                    flat.goto(url + "/#Inicio")
                    flat.get_by_role("button", name="Abrir planta").click()
                    expect(flat.locator(".house-plan")).to_be_visible()
                    expect(flat.locator(".room-title").filter(has_text="Salón")).to_be_visible()
                finally:
                    fallback.close()
                navigate(page, "Dispositivos")
                room.locator("summary").click()
                page.get_by_role("button", name="Ver detalles").first.click()
                page.get_by_role("button", name="Retirar módulo", exact=True).click()
                page.get_by_role("button", name="Cancelar", exact=True).click()
                expect(page.locator(".entity-card")).to_have_count(2)
                page.get_by_role("button", name="Ver detalles").first.click()
                page.get_by_role("button", name="Retirar módulo", exact=True).click()
                page.get_by_role("button", name="Confirmar retirada", exact=True).click()
                expect(page.locator(".entity-card")).to_have_count(0)
                page.reload()
                expect(page.get_by_role("heading", name="Tu casa empieza aquí")).to_be_visible()
                check_remove_fixture(page, url)
                assert not errors, errors
                result = {
                    "status": "passed",
                    "checks": [
                        "primer arranque",
                        "ciudad y día enviados desde Conexiones; memoria con enlaces largos desde 320 px",
                        "conversación desde el mapa, búsqueda de servicios y proveedor de tiempo persistente",
                        "Acceso, invitación, registro, perfil, cambio de contraseña y nuevo acceso",
                        "Entrada de voz y texto, onda y conversación activa en ambos temas",
                        "alta en cinco pasos",
                        "confirmación riesgo 2",
                        "conversación",
                        "JSON de herramientas escapado y desplegable",
                        "retirada y reinstalación de TEMPORIZADOR",
                        "móvil sin desbordamiento, conversación y exploración de secciones",
                        "Constructor en metros, mobiliario, tabiques, vista 3D, ubicación y retirada del módulo",
                        "plano editable: redimensionar, deshacer, descartar y persistir",
                        "maqueta 3D, capas, panel vinculado, exportación e importación del plano editable, colocación y persistencia de marcadores",
                        "gesto de conversación, ficha móvil de estancia, métricas y planta sin WebGL",
                        "recorrido por la maqueta editable, minimapa, movimiento y control de luz con confirmación",
                        "ajustes de apariencia persistentes",
                        "conexiones, biblioteca musical y listas privadas con dos sesiones",
                        "sin errores de JavaScript",
                        "12 secciones a 390, 820, 1024, 1440, 1920, 2560 y 3440 px",
                        "buscador Ctrl+K, filtros y detalle de dispositivos",
                        "temporizadores rápidos por el ejecutor",
                        "aclaración de siglas y procedencia de la consulta",
                    ],
                    "screenshots": str(reports),
                }
                (output / "e2e.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                print(json.dumps(result, ensure_ascii=False))
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(timeout=8)
        job.close()
        log.close()
        for attempt in range(30):
            try:
                runtime.cleanup()
                break
            except PermissionError:
                if attempt == 29:
                    raise
                time.sleep(0.1)


if __name__ == "__main__":
    main()
