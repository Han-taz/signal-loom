"""A chat turn stops its model call when the client disconnects (real HTTP server, B.3)."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from app.config import Settings
from app.domain.models import TradingMode
from app.main import create_app
from tests.test_api import StubBroker


class _StalledModel:
    """Never answers. Records whether its call was started and cancelled."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()

    def has_any_provider(self) -> bool:
        return True

    async def complete_json(self, **_: Any) -> str:
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return "{}"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["turn", "stream"])
async def test_disconnect_cancels_the_model_call_and_saves_nothing(
    tmp_path: Path, path: str
) -> None:
    model = _StalledModel()
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]  # pydantic-settings runtime override
        trading_mode=TradingMode.PAPER,
        database_path=tmp_path / "stop.db",
    )
    app = create_app(settings=settings, broker=StubBroker(), llm=model, start_scheduler=False)  # type: ignore[arg-type]  # only the chat methods are used
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}/api/v1/copilot"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(0.01)
                async with httpx.AsyncClient() as client:
                    turn = asyncio.create_task(
                        client.post(f"{base}/{path}", json={"message": "안녕", "page": "/"})
                    )
                    await model.started.wait()
                    assert not model.cancelled.is_set()
                    turn.cancel()
                    await model.cancelled.wait()
                    assert (await client.get(f"{base}/threads")).json() == []
        finally:
            server.should_exit = True
            await serving
