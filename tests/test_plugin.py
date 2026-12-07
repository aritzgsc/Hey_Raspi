import pytest

from heyraspi.plugins.host import PluginHost


@pytest.mark.asyncio
async def test_timer_plugin_runs_separately_and_rejects_bad_duration():
    host = PluginHost()
    valid = await host.translate({"seconds": 600})
    assert valid.tool == "timer.set" and valid.args == {"seconds": 600}
    with pytest.raises(ValueError):
        await host.translate({"seconds": 0})
    with pytest.raises(ValueError):
        await host.translate({"seconds": True})
