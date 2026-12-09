"""Mide el selector local con órdenes nuevas y peticiones que deben llegar al agente."""

import json
import sys
from collections import Counter
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from heyraspi.core.decision import decide  # noqa: E402
from heyraspi.gateway.simulated import SimulatedGateway  # noqa: E402

# Corpus de evaluación fijado por separado de los ejemplos de entrenamiento.
CASES = {
    "system.greeting": ["Raspi, buenas tardes", "Buenos días, Raspi"],
    "system.capabilities": [
        "¿Cuáles son tus herramientas disponibles?",
        "¿Qué puedes hacer por mí?",
        "Me vendría bien saber en qué me puedes ayudar",
    ],
    "timer.list": [
        "¿Qué temporizadores hay pendientes?",
        "Lista los temporizadores activos",
        "¿Cuántos relojes están en marcha?",
    ],
    "timer.set": [
        "Programa un temporizador de cuarenta y cinco minutos",
        "Ponme una cuenta atrás de quince segundos",
        "Avísame en una hora",
    ],
    "memory.list": [
        "Dime qué has guardado sobre mí",
        "Enséñame mis recuerdos guardados",
        "¿Qué preferencias tienes guardadas?",
    ],
    "sensor.read": [
        "Lee el sensor de la cocina",
        "¿Cuántos grados hay en el dormitorio?",
        "¿Me dices la humedad del dormitorio?",
    ],
    "lights.set": [
        "¿Puedes encender la luz de la cocina?",
        "Apaga la lámpara del dormitorio",
        "Sube la luz del dormitorio al setenta por ciento",
    ],
    "media.stop": ["Pausa la reproducción", "Quita la música, por favor", "Corta la canción"],
    None: [
        "¿Me hará falta un paraguas?",
        "Ahora enciéndela",
        "Pon otra igual",
        "Recuerda que los temporizadores son útiles",
        "Cuando llegue a casa apaga la luz del dormitorio",
        "Apaga la luz del dormitorio tras cinco minutos",
        "No dejes encendida la luz",
        "¿Por qué se apaga la luz de la cocina?",
        "¿Qué pronóstico de temperatura hay en la cocina para esta semana?",
        "Busca en internet cómo programar un temporizador",
        "Pon una cuenta atrás de dos horas y recuerda llamar a Juan",
        "¿Cómo puedo ver recuerdos eliminados?",
        "Dime los temporizadores de mañana",
        "Dime qué noticias hay en mi ciudad",
        "Apaga la luz del dormitorio o la de la cocina",
        "Apaga la luz de la cocina de mis vecinos",
        "Por favor, pon un temporizador sin activarlo todavía",
        "Cancela todos los avisos",
    ],
}


def measure() -> dict:
    home = SimulatedGateway()
    home.add_node("casa", "Cocina", "Cocina")
    home.add_node("mesa", "Mesa", "Dormitorio")
    started = perf_counter_ns()
    decide("¿Para qué sirves?", home.entities)
    cold_ms = (perf_counter_ns() - started) / 1e6

    counts: Counter[str] = Counter()
    errors = []
    rows = [(expected, phrase) for expected, phrases in CASES.items() for phrase in phrases]
    for expected, phrase in rows:
        proposal = decide(phrase, home.entities)
        chosen = proposal.tool if proposal else None
        if chosen == expected:
            counts["direct" if chosen else "correct_escalation"] += 1
        elif chosen is None:
            counts["simple_escalated"] += 1
        else:
            errors.append({"phrase": phrase, "expected": expected, "chosen": chosen})

    samples = []
    for _ in range(50):
        for _, phrase in rows:
            started = perf_counter_ns()
            decide(phrase, home.entities)
            samples.append((perf_counter_ns() - started) / 1e6)
    return {
        "cases": len(rows),
        "counts": dict(counts),
        "incorrect": errors,
        "first_decision_ms": round(cold_ms, 3),
        "warm_samples": len(samples),
        "p50_ms": round(median(samples), 3),
        "p95_ms": round(quantiles(samples, n=20)[18], 3),
    }


if __name__ == "__main__":
    result = measure()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(int(bool(result["incorrect"])))
