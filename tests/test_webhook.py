"""Run the integration webhook with real aiohttp and an isolated HA registry."""
import asyncio
import importlib.util
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer


async def exercise(payload):
    modules = {name: MagicMock() for name in (
        "homeassistant", "homeassistant.components", "homeassistant.const",
        "homeassistant.core", "homeassistant.helpers", "homeassistant.helpers.event",
        "homeassistant.helpers.storage", "homeassistant.helpers.dispatcher", "homeassistant.util",
    )}
    modules["homeassistant.const"].CONF_WEBHOOK_ID = "webhook_id"
    store = modules["homeassistant.helpers.storage"].Store.return_value
    store.async_load = AsyncMock(return_value={})
    store.async_save = AsyncMock()
    path = Path(__file__).parents[1] / "custom_components/manager_rifiuti/__init__.py"
    spec = importlib.util.spec_from_file_location("integration_test", path)
    integration = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {**modules, spec.name: integration}):
        spec.loader.exec_module(integration)
        hass, entry = MagicMock(), MagicMock()
        entry.data, entry.options = {"webhook_id": "test"}, {}
        hass.data = {}
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        await integration.async_setup_entry(hass, entry)
        handler = modules["homeassistant.components"].webhook.async_register.call_args.args[-1]

        async def endpoint(request):
            return await handler(hass, "test", request)

        app = web.Application()
        app.router.add_post("/", endpoint)
        async with TestClient(TestServer(app)) as client:
            response = await client.post("/", json=payload)
            assert response.status == 200
            assert await response.json() == {"ok": True, "count": len(payload["collections"])}
            store.async_save.assert_awaited_once()
            assert len(store.async_save.await_args.args[0]["collections"]) == len(payload["collections"])
            for invalid in ({"year": 2027}, {"year": 2027, "collections": [{"day": "bad"}]}):
                response = await client.post("/", json=invalid)
                assert response.status == 400
                assert (await response.json())["ok"] is False
            store.async_save.assert_awaited_once()


def test_acknowledgement_after_storage():
    asyncio.run(exercise({"year": 2027, "collections": [
        {"day": (date(2027, 1, 1) + timedelta(days=i)).isoformat(), "waste": "O"}
        for i in range(297)
    ]}))
