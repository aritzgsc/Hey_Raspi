from bench.laya_app_audit import score


def test_score_accepts_equivalent_brightness_shapes():
    expected = {
        "states": ["APPLIED"],
        "calls": [
            [
                "lights.set",
                {"entity_ids": ["light.porch"], "action": "set_brightness", "value": 45},
            ],
        ],
        "writes": [["light.porch", "set_brightness", 45]],
    }
    observed = {
        "brain": "laya",
        "state": "APPLIED",
        "steps": [
            {
                "tools": [
                    {
                        "name": "lights.set",
                        "arguments": {
                            "changes": [
                                {
                                    "entity_id": "light.porch",
                                    "action": "set_brightness",
                                    "value": 45,
                                }
                            ]
                        },
                    },
                ]
            },
        ],
    }
    checks, unexpected = score(observed, expected, expected["writes"], 200)
    assert checks["called"] and checks["decision"] and checks["writes"]
    assert not unexpected

    observed["steps"][0]["tools"][0]["arguments"]["changes"][0]["value"] = 46
    checks, _ = score(observed, expected, expected["writes"], 200)
    assert not checks["called"] and not checks["decision"]


def test_score_compares_unordered_reads_of_the_same_tool_by_target():
    expected = {
        "states": ["APPLIED"],
        "ordered": False,
        "calls": [
            ["sensor.read", {"entity_id": "sensor.a"}],
            ["sensor.read", {"entity_id": "sensor.b"}],
        ],
    }
    observed = {
        "brain": "laya",
        "state": "APPLIED",
        "steps": [
            {
                "tools": [
                    {"name": "sensor.read", "arguments": {"entity_id": key}}
                    for key in ("sensor.b", "sensor.a")
                ]
            }
        ],
    }
    checks, _ = score(observed, expected, [], 200)
    assert checks["called"] and checks["decision"]
