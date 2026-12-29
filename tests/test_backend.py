"""Automated tests for the Gemini Conversational Chatbot backend."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

import backend.database as db_module
import backend.gemini_service as gemini_module
import backend.main as main_module
from backend.database import Database
from backend.gemini_service import derive_title, format_gemini_error, safe_upload_path


class FakeGeminiService:
    """Deterministic stub replacing live Gemini API calls during tests."""

    def __init__(self) -> None:
        self.last_history: list[dict[str, Any]] = []
        self.last_user_text: str = ""
        self.last_model: str = ""

    def list_models(self, api_key: str) -> list[dict[str, Any]]:
        if api_key == "bad-key":
            raise RuntimeError("API_KEY_INVALID: API key not valid")
        return [
            {"id": "gemini-helium", "display_name": "Gemini Helium", "description": "Fast default"},
            {"id": "gemini-4-neon", "display_name": "Gemini 4 Neon", "description": "Smart"},
        ]

    def stream_chat(
        self,
        *,
        api_key: str,
        model: str,
        history_messages: list[dict[str, Any]],
        user_text: str,
        user_attachments: list[dict[str, Any]] | None = None,
        system_instruction: str | None = None,
        temperature: float = 0.7,
        max_output_tokens: int | None = None,
        upload_dir: Path | None = None,
    ) -> Iterator[dict[str, Any]]:
        if api_key == "bad-key":
            raise RuntimeError("API_KEY_INVALID: bad-key is invalid")
        self.last_history = list(history_messages)
        self.last_user_text = user_text
        self.last_model = model
        yield {"type": "token", "text": "Hello "}
        yield {"type": "token", "text": f"from {model}! "}
        yield {"type": "token", "text": f"(turns={len(history_messages)}, att={len(user_attachments or [])})"}
        yield {"type": "done", "prompt_tokens": 12, "output_tokens": 9}


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, FakeGeminiService]:
    test_db_path = tmp_path / "test.db"
    test_upload_dir = tmp_path / "uploads"
    test_upload_dir.mkdir(parents=True, exist_ok=True)

    test_db = Database(db_path=test_db_path)
    test_db.init_db()
    fake_gemini = FakeGeminiService()

    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module, "gemini_service", fake_gemini)
    monkeypatch.setattr(main_module, "UPLOAD_DIR", test_upload_dir)
    monkeypatch.setattr(gemini_module, "UPLOAD_DIR", test_upload_dir)
    monkeypatch.setattr(db_module, "DB_PATH", test_db_path)
    monkeypatch.setattr(main_module, "get_server_api_key", lambda: None)
    monkeypatch.setattr(main_module, "resolve_api_key", lambda override=None: (override or "").strip() or None)
    monkeypatch.setenv("GEMINI_API_KEY", "")

    # Also redirect safe_upload_path inside main_module to test_upload_dir
    orig_safe = gemini_module.safe_upload_path
    monkeypatch.setattr(
        main_module,
        "safe_upload_path",
        lambda name, upload_dir=None: orig_safe(name, upload_dir=test_upload_dir),
    )

    with TestClient(main_module.app) as tc:
        yield tc, fake_gemini


def test_health_and_config(client: tuple[TestClient, FakeGeminiService]) -> None:
    tc, _ = client
    assert tc.get("/api/health").json() == {"status": "ok"}

    cfg = tc.get("/api/config").json()
    assert cfg["has_server_key"] is False
    assert "api_key" not in cfg
    assert isinstance(cfg["curated_models"], list) and len(cfg["curated_models"]) > 0


def test_models_live_and_error_redaction(client: tuple[TestClient, FakeGeminiService]) -> None:
    tc, _ = client
    # No key -> curated fallback
    res = tc.get("/api/models")
    assert res.status_code == 200
    assert res.json()["live"] is False

    # Valid header key -> live stub
    res = tc.get("/api/models?strict=1", headers={"X-Gemini-Api-Key": "valid-key"})
    assert res.status_code == 200
    assert res.json()["live"] is True
    assert res.json()["models"][0]["id"] == "gemini-helium"

    # Bad header key -> 400 with clean message
    res = tc.get("/api/models?strict=1", headers={"X-Gemini-Api-Key": "bad-key"})
    assert res.status_code == 400
    assert "invalid" in res.json()["detail"].lower()

    # Verify secret redaction helper
    redacted = format_gemini_error(RuntimeError("boom secret123 failed"), api_key="secret123")
    assert "secret123" not in redacted
    assert "[REDACTED]" in redacted


def test_conversation_crud_search_and_export(client: tuple[TestClient, FakeGeminiService]) -> None:
    tc, fake = client
    created = tc.post("/api/conversations", json={"title": "New chat", "temperature": 0.4})
    assert created.status_code == 201
    conv_id = created.json()["conversation"]["id"]

    # Missing API key returns 400
    missing = tc.post(f"/api/conversations/{conv_id}/chat", json={"message": "Hi"})
    assert missing.status_code == 400

    # Turn 1 (streaming)
    r1 = tc.post(
        f"/api/conversations/{conv_id}/chat",
        headers={"X-Gemini-Api-Key": "good-key"},
        json={"message": "Explain SQLite WAL mode concisely"},
    )
    assert r1.status_code == 200
    events1 = _parse_sse(r1.text)
    event_names = [name for name, _ in events1]
    assert "meta" in event_names and "token" in event_names and "done" in event_names

    meta1 = dict(events1)["meta"]
    assert meta1["conversation"]["title"] == "Explain SQLite WAL mode concisely"
    assert dict(events1)["done"]["message"]["prompt_tokens"] == 12

    # Turn 2 passes prior history
    r2 = tc.post(
        f"/api/conversations/{conv_id}/chat",
        headers={"X-Gemini-Api-Key": "good-key"},
        json={"message": "Give a Python example", "model": "gemini-4-neon"},
    )
    assert r2.status_code == 200
    assert len(fake.last_history) == 2
    assert fake.last_model == "gemini-4-neon"

    # Search finds message content
    found = tc.get("/api/conversations?q=WAL").json()["conversations"]
    assert len(found) == 1 and found[0]["id"] == conv_id
    not_found = tc.get("/api/conversations?q=nonexistent_xyz").json()["conversations"]
    assert not_found == []

    # Rename does not get lost
    patched = tc.patch(f"/api/conversations/{conv_id}", json={"title": "SQLite Notes"})
    assert patched.status_code == 200
    assert patched.json()["conversation"]["title"] == "SQLite Notes"

    # Export Markdown & JSON
    md_res = tc.get(f"/api/conversations/{conv_id}/export?format=md")
    assert md_res.status_code == 200
    assert "# SQLite Notes" in md_res.text
    json_res = tc.get(f"/api/conversations/{conv_id}/export?format=json")
    assert json_res.status_code == 200
    assert len(json_res.json()["messages"]) == 4

    # Edit first user message and resend
    first_user_id = meta1["user_message"]["id"]
    r3 = tc.post(
        f"/api/conversations/{conv_id}/chat",
        headers={"X-Gemini-Api-Key": "good-key"},
        json={"message": "Explain indexes instead", "edit_message_id": first_user_id},
    )
    assert r3.status_code == 200
    after_edit = tc.get(f"/api/conversations/{conv_id}").json()
    assert len(after_edit["messages"]) == 2
    assert after_edit["conversation"]["title"] == "SQLite Notes"  # custom title preserved!

    # Regenerate last model reply
    model_msg_id = after_edit["messages"][1]["id"]
    regen = tc.post(
        f"/api/conversations/{conv_id}/regenerate",
        headers={"X-Gemini-Api-Key": "good-key"},
        json={"target_message_id": model_msg_id},
    )
    assert regen.status_code == 200
    after_regen = tc.get(f"/api/conversations/{conv_id}").json()["messages"]
    assert len(after_regen) == 2
    assert after_regen[1]["id"] != model_msg_id

    # Delete conversation
    assert tc.delete(f"/api/conversations/{conv_id}").status_code == 200
    assert tc.get(f"/api/conversations/{conv_id}").status_code == 404


def test_uploads_and_path_traversal_protection(client: tuple[TestClient, FakeGeminiService]) -> None:
    tc, fake = client
    up = tc.post(
        "/api/uploads",
        files={"file": ("notes.md", b"# Hello RAG", "text/markdown")},
    )
    assert up.status_code == 200
    att = up.json()
    assert att["kind"] == "text"
    assert att["name"] == "notes.md"

    # Serve valid file with nosniff header
    served = tc.get(f"/api/uploads/{att['stored_name']}")
    assert served.status_code == 200
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.content == b"# Hello RAG"

    # Reject unsupported file type
    bad = tc.post("/api/uploads", files={"file": ("script.exe", b"MZ", "application/octet-stream")})
    assert bad.status_code == 400

    # Block path traversal
    assert safe_upload_path("../../.env") is None
    assert tc.get("/api/uploads/..%2F..%2F.env").status_code == 404

    # Attach uploaded file to chat turn
    conv_id = tc.post("/api/conversations", json={}).json()["conversation"]["id"]
    r = tc.post(
        f"/api/conversations/{conv_id}/chat",
        headers={"X-Gemini-Api-Key": "good-key"},
        json={"message": "Summarize this", "attachments": [att]},
    )
    assert r.status_code == 200
    assert "att=1" in r.text

    # Deleting conversation removes orphaned file
    tc.delete(f"/api/conversations/{conv_id}")
    assert tc.get(f"/api/uploads/{att['stored_name']}").status_code == 404


def test_derive_title() -> None:
    assert derive_title("") == "New chat"
    assert derive_title("", [{"name": "report.pdf"}]) == "File: report.pdf"
    long_text = "How do I build a production ready conversational chatbot with streaming responses and SQLite?"
    title = derive_title(long_text)
    assert len(title) <= 55 and title.endswith("...")
