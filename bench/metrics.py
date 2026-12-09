def scaling(serial: float, parallel: float, workers: int) -> dict[str, float]:
    if serial <= 0 or parallel <= 0 or workers < 1:
        raise ValueError("Las medidas y el número de trabajadores deben ser positivos")
    speedup = serial / parallel
    fraction = (1 / speedup - 1 / workers) / (1 - 1 / workers) if workers > 1 else 1.0
    return {"speedup": speedup, "efficiency": speedup / workers, "sequential_fraction": fraction}
