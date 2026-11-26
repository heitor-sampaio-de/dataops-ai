import asyncio
import json
import os
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.main import create_app
from dataops_ai.config.settings import Settings
from dataops_ai.db.models import ChatSession
from dataops_ai.db.session import create_engine

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        os.getenv("DATAOPS_TEST_POSTGRES") != "1",
        reason="Set DATAOPS_TEST_POSTGRES=1 after migrating the local database",
    ),
]


def test_chat_session_round_trip(capsys: pytest.CaptureFixture[str]) -> None:
    settings = Settings(ollama_model="", api_auth_enabled=False)
    app = create_app(settings)
    title = f"Integration test {uuid4()}"
    session_id: UUID | None = None

    async def cleanup(created_id: UUID) -> None:
        engine = create_engine(settings)
        try:
            async with AsyncSession(engine) as db, db.begin():
                await db.execute(
                    delete(ChatSession).where(ChatSession.id == created_id)
                )
        finally:
            await engine.dispose()

    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            response = client.post("/v1/chat/sessions", json={"title": title})
            assert response.status_code == 201
            session_id = UUID(response.json()["id"])
            session_path = f"/v1/chat/sessions/{session_id}"
            assert client.get(session_path).json()["messages"] == []
            assert any(
                entry["title"] == title
                for entry in client.get("/v1/chat/sessions").json()
            )
            assert client.get(f"/v1/chat/sessions/{uuid4()}").status_code == 404
            response = client.post(
                session_path + "/messages",
                json={"message": "What machine are you running on?"},
            )
            assert response.status_code == 201
            turn = response.json()
            assert turn["assistant"]["tools_called"] == ["system_info"]
            assert turn["assistant"]["model"] is None
            assert turn["user"]["request_id"] == response.headers["X-Request-ID"]
            assert turn["assistant"]["request_id"] == response.headers["X-Request-ID"]
        with TestClient(
            create_app(settings), base_url="http://127.0.0.1"
        ) as new_client:
            items = new_client.get(session_path).json()["messages"]
            assert items == [turn["user"], turn["assistant"]]

        events = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
        tool_event = next(
            event for event in events if event["event"] == "tool_execution_completed"
        )
        assert tool_event["chat_session_id"] == str(session_id)
        assert tool_event["message_id"] == turn["assistant"]["id"]
        assert tool_event["request_id"] == turn["assistant"]["request_id"]
        assert turn["user"]["content"] not in json.dumps(events)
        assert turn["assistant"]["content"] not in json.dumps(events)
    finally:
        if session_id is not None:
            asyncio.run(cleanup(session_id))
