"""Compare the production P3 router against the previous baseline CSVs.

No Qwen, house, network, tools or writes. Production stops on an abstention;
compare only the reached prefix of the isolated benchmark, not raw TOP1.
"""

import argparse
import ast
import asyncio
import csv
import json
from pathlib import Path
from types import SimpleNamespace

from heyraspi.brain.laya_brain import INTENTS
from heyraspi.brain.laya_pilot import PilotLayaBrain
from heyraspi.brain.laya_pilot_contract import FAMILIES, LABELS, baseline_catalogue, baseline_state, serialize
from heyraspi.brain.plan import Clarify
from heyraspi.core.agent import Session
from heyraspi.core.models import Identity
from heyraspi.core.tools import TOOLS
from heyraspi.llm.laya import Laya


class RecordingLaya(Laya):
    """Record actual inputs without changing inference or selection."""
    def __init__(self, folder):
        super().__init__(folder)
        self.jobs = []

    async def choose_with_metrics(self, text, question, options):
        result = await super().choose_with_metrics(text, question, options)
        self.jobs.append((text, question, list(options.items()), result))
        return result


async def run(args):
    # The original laboratory contract is imported independently, not replaced.
    import importlib.util
    source = args.lab / "p3-lab" / "laya_pilot_contract.py"
    spec = importlib.util.spec_from_file_location("frozen_p3_contract", source)
    contract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(contract)
    intents = json.loads((args.lab / "p3-lab" / "intents.json").read_text(encoding="utf-8"))
    if intents != INTENTS:
        raise ValueError("El catálogo de descripciones difiere del laboratorio")
    laya = RecordingLaya(args.lab / "models" / "p3")
    if laya.profile != "p3" or not laya.installed:
        raise ValueError("P3 no está instalado")
    engine = SimpleNamespace(laya=laya, model=None, inference_lock=asyncio.Lock())
    brain = PilotLayaBrain(engine)
    schemas = {tool: TOOLS[tool]["schema"] for tools in FAMILIES.values() for tool in tools}
    available = baseline_catalogue(schemas, INTENTS)
    errors = []
    for suite in args.suite:
        path = args.lab / "results" / f"p3.baseline.{suite}.full.t4.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            text = row["prompt"]
            previous = ast.literal_eval(row["steps"])
            expected = []
            for old in previous:
                expected.append(old)
                if not old["accepted"] or old["choice"] == "aclarar":
                    break
            laya.jobs.clear()
            session = Session(Identity("parity", "admin", "web"), "parity", [], [], {}, user_text=text)
            data = baseline_state(text, available)
            try:
                await brain.choose_tool(session, serialize(data), schemas)
            except Clarify:
                pass
            if len(laya.jobs) != len(expected):
                errors.append((suite, text, "number of reached decisions"))
            family = next((step["choice"] for step in previous if step["stage"] == "familia"), None)
            for (state_text, question, options, result), old in zip(laya.jobs, expected):
                menu = None if old["stage"] == "modo" else contract.LABELS if old["stage"] == "familia" else {tool: intents[tool] for tool in contract.FAMILIES[family]}
                reference = contract.spec(old["stage"], menu)
                state_expected = contract.serialize(contract.state(text, capacidades=list(contract.FAMILIES)))
                matches = (state_text == state_expected and question == reference["instructions"]
                           and options == list(reference["criteria"].items())
                           and result.choice == (old["choice"] if old["accepted"] else None)
                           and result.top_probability is not None
                           and abs(result.top_probability - old["score"]) <= 0.005
                           and result.margin is not None and abs(result.margin-old["margin"]) <= 0.005)
                if not matches:
                    errors.append((suite, text, old["stage"]))
        print(f"{suite}: {len(rows)} requests, production baseline vs frozen lab", flush=True)
    for error in errors:
        print("FAIL", *error)
    print(f"P3 ROUTE PARITY: {'PASS' if not errors else 'FAIL'} ({len(errors)} mismatches)")
    return bool(errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, default=Path(".local/decision-lab"))
    parser.add_argument("--suite", nargs="+", default=["smoke", "basic", "holdout", "challenge"],
                        choices=["smoke", "basic", "holdout", "challenge"])
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
