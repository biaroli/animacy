from __future__ import annotations

import socket

import aiohttp
from aiohttp import web

from animacy import __version__
from animacy.app import Services, create_app
from animacy.core.settings import Settings
from tests.helpers import run


async def serve_and_get(paths, extra_routes=None):
    services = Services(Settings(), None)
    app = create_app(services)
    for path, handler in (extra_routes or {}).items():
        app.router.add_get(path, handler)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    await web.SockSite(runner, sock).start()
    results = []
    try:
        async with aiohttp.ClientSession() as session:
            for path in paths:
                async with session.get(f"http://127.0.0.1:{port}{path}") as resp:
                    results.append((resp.status, await resp.json()))
    finally:
        await runner.cleanup()
    return results


def test_health_and_info():
    (status, health), (status2, info) = run(serve_and_get(["/health", "/v1/info"]))
    assert status == 200 and health == {"ok": True, "version": __version__}
    assert status2 == 200 and info["version"] == __version__
    assert {"python", "aiohttp", "protocols", "games"} <= set(info)
    assert info["protocols"] == ["bethesda_http", "native_v1"]


def test_a_crashing_handler_returns_json_500_and_the_server_keeps_going():
    async def boom(_):
        raise RuntimeError("kaboom with sk-should-not-leak-0123456789")

    from animacy.core.secrets import remember
    remember("sk-should-not-leak-0123456789")
    results = run(serve_and_get(["/boom", "/health"], {"/boom": boom}))
    (status, body), (status2, _) = results
    assert status == 500 and body["ok"] is False and "kaboom" in body["detail"]
    assert "sk-should-not-leak" not in body["detail"]
    assert status2 == 200
