import json
import time

import httpx

start = time.perf_counter()
try:
    with httpx.Client(timeout=30, trust_env=False) as c:
        r = c.post(
            "http://127.0.0.1:11434/api/chat",
            json={
                "model": "qwen3.5:4b",
                "stream": False,
                "think": False,
                "messages": [{"role": "user", "content": "Responde solo Hola."}],
                "options": {"num_ctx": 512, "num_predict": 8, "temperature": 0},
            },
        )
        r.raise_for_status()
        print(
            json.dumps(
                {"duration": time.perf_counter() - start, "reply": r.json()}, ensure_ascii=False
            )
        )
except Exception as e:
    print(json.dumps({"duration": time.perf_counter() - start, "error": type(e).__name__}))
