import asyncio
import json
import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from heyraspi.llm.backends import OllamaModel


async def main():
    started = time.perf_counter()
    try:
        result = await OllamaModel("qwen3.5:4b", timeout=60).propose(
            "Hola. Preséntate en una frase.", ["device.set_state", "sensor.read", "timer.set"]
        )
        record = {"status": "passed", "reply": result if isinstance(result, str) else str(result)}
    except Exception as exc:
        record = {"status": "failed", "error": type(exc).__name__}
    record.update(
        machine=platform.node(),
        date=datetime.now(UTC).isoformat(),
        command="python scripts/llm_smoke.py",
        seconds=time.perf_counter() - started,
        model="qwen3.5:4b",
        scope="PC; no selección ni medida de Pi",
    )
    Path("reports/llm_smoke.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(record, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
