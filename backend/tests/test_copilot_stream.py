"""The chat stream shows each tool step while the model still works (real HTTP server)."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from app.config import Settings
from app.domain.models import TradingMode
from app.main import create_app
from tests.test_api import StubBroker


class _GatedModel:
    """Asks for one tool, then holds its answer until the test has seen that step."""

    def __init__(self) -> None:
        self.may_answer = asyncio.Event()

    def has_any_provider(self) -> bool:
        return True

    async def complete_json(self, *, system_prompt: str, user_prompt: str, **_: Any) -> str:
        if "classify Korean/English" in system_prompt:
            return json.dumps({"intent": "general_help"})
        if not json.loads(user_prompt)["tool_observations"]:
            calls = [{"name": "list_watches", "arguments": {}}]
            return json.dumps({"type": "tool_calls", "calls": calls})
        await self.may_answer.wait()
        return json.dumps({"type": "final", "markdown": "감시는 없어요.", "suggestions": []})


@asynccontextmanager
async def _serve(tmp_path: Path, model: _GatedModel) -> AsyncIterator[tuple[httpx.AsyncClient, Any]]:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]  # pydantic-settings runtime override
        trading_mode=TradingMode.PAPER,
        database_path=tmp_path / "stream.db",
    )
    app = create_app(settings=settings, broker=StubBroker(), llm=model, start_scheduler=False)  # type: ignore[arg-type]  # only the chat methods are used
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}/api/v1/copilot"
        try:
            async with asyncio.timeout(10), httpx.AsyncClient(base_url=base) as client:
                while not server.started:
                    await asyncio.sleep(0.01)
                yield client, app
        finally:
            server.should_exit = True
            await serving


@pytest.mark.asyncio
async def test_steps_arrive_before_the_answer(tmp_path: Path) -> None:
    model = _GatedModel()
    async with (
        _serve(tmp_path, model) as (client, _),
        client.stream("POST", "/stream", json={"message": "안녕", "page": "/"}) as response,
    ):
        lines = response.aiter_lines()
        started, ended = json.loads(await anext(lines)), json.loads(await anext(lines))
        assert (started["type"], started["step"], started["state"]) == ("step", 1, "running")
        assert (ended["step"], ended["state"], ended["label_ko"]) == (1, "done", "감시 목록 조회")
        model.may_answer.set()
        rest = [json.loads(line) async for line in lines]
        assert [record["type"] for record in rest if "type" in record] == ["meta", "done"]
        assert rest[-1]["reply_text"] == "감시는 없어요."
        assert [call["tool"] for call in rest[-1]["tool_calls"]] == ["list_watches"]


@pytest.mark.asyncio
async def test_a_failed_turn_ends_with_an_error_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _serve(tmp_path, _GatedModel()) as (client, app):

        async def broken(*_: Any, **__: Any) -> None:
            raise RuntimeError("secret detail")

        monkeypatch.setattr(app.state.copilot_service, "handle_turn", broken)
        response = await client.post("/stream", json={"message": "안녕", "page": "/"})
        (record,) = [json.loads(line) for line in response.text.splitlines()]
        assert (record["type"], record["code"]) == ("error", "turn_failed")
        assert "secret detail" not in response.text
