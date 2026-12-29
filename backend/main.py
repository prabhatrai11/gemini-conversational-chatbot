"""FastAPI backend for the Gemini Conversational Chatbot."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import (
    ALLOWED_BINARY_DOC_TYPES,
    ALLOWED_IMAGE_TYPES,
    ALLOWED_TEXT_EXTENSIONS,
    CURATED_MODELS,
    DEFAULT_MODEL,
    DEFAULT_SYSTEM_INSTRUCTION,
    FRONTEND_DIR,
    MAX_ATTACHMENTS_PER_MESSAGE,
    MAX_UPLOAD_BYTES,
    MAX_UPLOAD_MB,
    UPLOAD_DIR,
    ensure_directories,
    get_server_api_key,
    resolve_api_key,
)
from .database import Database
from .gemini_service import GeminiService, derive_title, format_gemini_error, safe_upload_path

db = Database()
gemini_service = GeminiService()


class CreateConversationRequest(BaseModel):
    title: str = Field(default="New chat", max_length=120)
    model: str | None = Field(default=None, max_length=120)
    system_instruction: str | None = Field(default=None, max_length=8000)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=65536)


class UpdateConversationRequest(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    model: str | None = Field(default=None, max_length=120)
    system_instruction: str | None = Field(default=None, max_length=8000)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=65536)


class AttachmentRef(BaseModel):
    id: str = Field(max_length=64)
    name: str = Field(max_length=255)
    stored_name: str = Field(max_length=64)
    mime_type: str = Field(max_length=128)
    size: int = Field(ge=0)
    kind: str = Field(pattern="^(image|pdf|text)$")


class ChatRequest(BaseModel):
    message: str = Field(default="", max_length=100_000)
    attachments: list[AttachmentRef] = Field(default_factory=list, max_length=MAX_ATTACHMENTS_PER_MESSAGE)
    model: str | None = Field(default=None, max_length=120)
    system_instruction: str | None = Field(default=None, max_length=8000)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=65536)
    edit_message_id: str | None = Field(default=None, max_length=64)


class RegenerateRequest(BaseModel):
    target_message_id: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=120)
    system_instruction: str | None = Field(default=None, max_length=8000)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=65536)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    ensure_directories()
    db.init_db()
    yield


app = FastAPI(
    title="Gemini Conversational Chatbot API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _sse_event(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _cleanup_uploads(candidate_names: list[str]) -> None:
    unreferenced = db.get_unreferenced_uploads(candidate_names)
    for name in unreferenced:
        path = safe_upload_path(name)
        if path and path.is_file():
            try:
                path.unlink()
            except OSError:
                pass


def _validate_attachments(attachments: list[AttachmentRef]) -> list[dict[str, Any]]:
    validated: list[dict[str, Any]] = []
    for att in attachments:
        path = safe_upload_path(att.stored_name)
        if not path or not path.is_file():
            raise HTTPException(
                status_code=400,
                detail=f"Attachment '{att.name}' could not be found. Please upload it again.",
            )
        validated.append(
            {
                "id": att.id,
                "name": Path(att.name).name[:255] or "attachment",
                "stored_name": att.stored_name,
                "mime_type": att.mime_type,
                "size": path.stat().st_size,
                "kind": att.kind,
            }
        )
    return validated


def _stream_gemini_sse(
    *,
    request: Request,
    conversation_id: str,
    api_key: str,
    model: str,
    history_messages: list[dict[str, Any]],
    user_text: str,
    user_attachments: list[dict[str, Any]],
    system_instruction: str,
    temperature: float,
    max_output_tokens: int | None,
    initial_events: list[tuple[str, dict[str, Any]]] | None = None,
) -> StreamingResponse:
    """Bridge synchronous Gemini streaming into a non-blocking SSE response."""

    async def event_generator() -> AsyncIterator[str]:
        for evt_name, evt_data in initial_events or []:
            yield _sse_event(evt_name, evt_data)

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        stop_event = threading.Event()

        def worker() -> None:
            try:
                for item in gemini_service.stream_chat(
                    api_key=api_key,
                    model=model,
                    history_messages=history_messages,
                    user_text=user_text,
                    user_attachments=user_attachments,
                    system_instruction=system_instruction,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                    upload_dir=UPLOAD_DIR,
                ):
                    if stop_event.is_set():
                        break
                    loop.call_soon_threadsafe(queue.put_nowait, (item["type"], item))
            except Exception as exc:
                msg = format_gemini_error(exc, api_key=api_key)
                loop.call_soon_threadsafe(queue.put_nowait, ("error", {"message": msg}))
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, ("_end", None))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        chunks: list[str] = []
        prompt_tokens: int | None = None
        output_tokens: int | None = None
        finished = False
        errored = False

        try:
            while True:
                if await request.is_disconnected():
                    stop_event.set()
                    break

                try:
                    kind, payload = await asyncio.wait_for(queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue

                if kind == "token":
                    token_text = payload["text"]
                    chunks.append(token_text)
                    yield _sse_event("token", {"text": token_text})
                elif kind == "done":
                    prompt_tokens = payload.get("prompt_tokens")
                    output_tokens = payload.get("output_tokens")
                    finished = True
                elif kind == "error":
                    errored = True
                    yield _sse_event("error", {"message": payload["message"]})
                    break
                elif kind == "_end":
                    break
        finally:
            stop_event.set()

        full_text = "".join(chunks)
        if full_text and not errored:
            saved_msg = db.add_message(
                conversation_id,
                "model",
                full_text,
                model=model,
                prompt_tokens=prompt_tokens,
                output_tokens=output_tokens,
            )
            if finished:
                yield _sse_event("done", {"message": saved_msg})
        elif finished and not errored:
            saved_msg = db.add_message(
                conversation_id,
                "model",
                "(No response text returned by the model.)",
                model=model,
                prompt_tokens=prompt_tokens,
                output_tokens=output_tokens,
            )
            yield _sse_event("done", {"message": saved_msg})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
def get_config() -> dict[str, Any]:
    return {
        "has_server_key": get_server_api_key() is not None,
        "default_model": DEFAULT_MODEL,
        "default_system_instruction": DEFAULT_SYSTEM_INSTRUCTION,
        "max_upload_mb": MAX_UPLOAD_MB,
        "max_attachments": MAX_ATTACHMENTS_PER_MESSAGE,
        "curated_models": CURATED_MODELS,
    }


@app.get("/api/models")
def list_models(
    strict: bool = Query(default=False),
    x_gemini_api_key: str | None = Header(default=None),
) -> Any:
    api_key = resolve_api_key(x_gemini_api_key)
    if not api_key:
        if strict:
            raise HTTPException(
                status_code=400,
                detail="No Gemini API key provided. Enter your key in Settings or set GEMINI_API_KEY in .env.",
            )
        return {
            "models": CURATED_MODELS,
            "live": False,
            "source": "curated",
            "message": "Add a Gemini API key to load live models for your account.",
        }

    try:
        models = gemini_service.list_models(api_key)
        return {
            "models": models,
            "live": True,
            "source": "gemini_api",
            "message": f"Loaded {len(models)} live Gemini models.",
        }
    except Exception as exc:
        msg = format_gemini_error(exc, api_key=api_key)
        if strict:
            return JSONResponse(status_code=400, content={"detail": msg})
        return {
            "models": CURATED_MODELS,
            "live": False,
            "source": "curated_fallback",
            "message": msg,
        }


@app.post("/api/uploads")
async def upload_file(file: UploadFile = File(...)) -> dict[str, Any]:
    ensure_directories()
    original_name = Path(file.filename or "file").name[:255] or "file"
    ext = Path(original_name).suffix.lower()
    raw_mime = (file.content_type or "").split(";")[0].strip().lower()

    if raw_mime in ALLOWED_IMAGE_TYPES:
        kind = "image"
        save_ext = ALLOWED_IMAGE_TYPES[raw_mime]
        final_mime = raw_mime
    elif raw_mime in ALLOWED_BINARY_DOC_TYPES or ext == ".pdf":
        kind = "pdf"
        save_ext = "pdf"
        final_mime = "application/pdf"
    elif ext in ALLOWED_TEXT_EXTENSIONS or raw_mime.startswith("text/") or raw_mime == "application/json":
        kind = "text"
        clean_ext = ext.lstrip(".")
        save_ext = clean_ext if (clean_ext.isalnum() and 1 <= len(clean_ext) <= 8) else "txt"
        final_mime = raw_mime or mimetypes.guess_type(original_name)[0] or "text/plain"
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{original_name}'. Upload images (PNG/JPG/WEBP/GIF), PDFs, or text/code files.",
        )

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"File exceeds the {MAX_UPLOAD_MB} MB upload limit.")
    if len(data) == 0:
        raise HTTPException(status_code=400, detail="Cannot upload an empty file.")

    file_id = uuid.uuid4().hex
    stored_name = f"{file_id}.{save_ext}"
    dest = safe_upload_path(stored_name)
    if not dest:
        raise HTTPException(status_code=500, detail="Could not resolve safe upload destination.")

    dest.write_bytes(data)
    return {
        "id": file_id,
        "name": original_name,
        "stored_name": stored_name,
        "mime_type": final_mime,
        "size": len(data),
        "kind": kind,
    }


@app.get("/api/uploads/{stored_name}")
def serve_upload(stored_name: str) -> Response:
    path = safe_upload_path(stored_name)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="Upload not found.")

    ext_mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".pdf": "application/pdf",
    }
    guessed_mime = (
        ext_mime_map.get(path.suffix.lower())
        or mimetypes.guess_type(str(path))[0]
        or "application/octet-stream"
    )
    is_image = guessed_mime in ALLOWED_IMAGE_TYPES
    headers = {"X-Content-Type-Options": "nosniff"}
    if not is_image:
        headers["Content-Disposition"] = f'attachment; filename="{path.name}"'
    return FileResponse(path, media_type=guessed_mime, headers=headers)


@app.get("/api/conversations")
def list_conversations(q: str | None = Query(default=None, max_length=200)) -> dict[str, Any]:
    return {"conversations": db.list_conversations(search=q)}


@app.post("/api/conversations", status_code=201)
def create_conversation(body: CreateConversationRequest) -> dict[str, Any]:
    conv = db.create_conversation(
        title=body.title,
        model=body.model,
        system_instruction=body.system_instruction,
        temperature=body.temperature,
        max_output_tokens=body.max_output_tokens,
    )
    return {"conversation": conv}


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str) -> dict[str, Any]:
    conv = db.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = db.get_messages(conversation_id)
    return {"conversation": conv, "messages": messages}


@app.patch("/api/conversations/{conversation_id}")
def update_conversation(conversation_id: str, body: UpdateConversationRequest) -> dict[str, Any]:
    fields_set = body.model_fields_set
    conv = db.update_conversation(
        conversation_id,
        title=body.title if "title" in fields_set else None,
        model=body.model if "model" in fields_set else None,
        system_instruction=body.system_instruction if "system_instruction" in fields_set else None,
        temperature=body.temperature if "temperature" in fields_set else None,
        max_output_tokens=body.max_output_tokens,
        update_max_output_tokens="max_output_tokens" in fields_set,
        touch_updated_at="title" in fields_set,
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return {"conversation": conv}


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: str) -> dict[str, Any]:
    deleted, candidates = db.delete_conversation(conversation_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    _cleanup_uploads(candidates)
    return {"deleted": True, "id": conversation_id}


@app.delete("/api/conversations")
def delete_all_conversations() -> dict[str, Any]:
    count, candidates = db.delete_all_conversations()
    _cleanup_uploads(candidates)
    return {"deleted_count": count}


@app.get("/api/conversations/{conversation_id}/export")
def export_conversation(
    conversation_id: str,
    format: str = Query(default="md", pattern="^(md|json)$"),
) -> Response:
    conv = db.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = db.get_messages(conversation_id)

    safe_slug = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in conv["title"]).strip("-")
    filename = (safe_slug[:60] or "conversation") + f".{format}"

    if format == "json":
        payload = json.dumps({"conversation": conv, "messages": messages}, indent=2, ensure_ascii=False)
        return Response(
            content=payload,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    lines = [
        f"# {conv['title']}",
        "",
        f"- **Model:** `{conv['model']}`",
        f"- **Temperature:** `{conv['temperature']}`",
        f"- **Updated:** `{conv['updated_at']}`",
        "",
    ]
    if conv.get("system_instruction"):
        lines.extend([f"> **System Instruction:** {conv['system_instruction']}", ""])
    lines.append("---")
    lines.append("")

    for msg in messages:
        speaker = "You" if msg["role"] == "user" else f"Gemini ({msg.get('model') or conv['model']})"
        lines.append(f"## {speaker}")
        lines.append("")
        if msg.get("attachments"):
            att_list = ", ".join(f"`{a.get('name', 'file')}`" for a in msg["attachments"])
            lines.append(f"*Attachments:* {att_list}")
            lines.append("")
        lines.append(msg["content"] or "")
        lines.append("")

    return Response(
        content="\n".join(lines),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/conversations/{conversation_id}/chat")
async def chat_stream(
    conversation_id: str,
    body: ChatRequest,
    request: Request,
    x_gemini_api_key: str | None = Header(default=None),
) -> StreamingResponse:
    conv = db.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    api_key = resolve_api_key(x_gemini_api_key)
    if not api_key:
        raise HTTPException(
            status_code=400,
            detail="Missing Gemini API key. Open Settings to paste your key or configure GEMINI_API_KEY in .env.",
        )

    user_text = body.message.strip()
    attachments = _validate_attachments(body.attachments)
    if not user_text and not attachments:
        raise HTTPException(status_code=400, detail="Enter a message or attach a file before sending.")

    # Apply per-request settings overrides and persist them on the conversation
    fields_set = body.model_fields_set
    model = (body.model or conv["model"] or DEFAULT_MODEL).strip()
    system_instruction = conv["system_instruction"] if "system_instruction" not in fields_set or body.system_instruction is None else body.system_instruction.strip()
    temperature = conv["temperature"] if body.temperature is None else body.temperature
    max_output_tokens = body.max_output_tokens if "max_output_tokens" in fields_set else conv["max_output_tokens"]

    truncated_candidates: list[str] = []
    if body.edit_message_id:
        found = db.get_message_with_rowid(conversation_id, body.edit_message_id)
        if not found:
            raise HTTPException(status_code=404, detail="Message to edit was not found.")
        target_msg, rowid = found
        if target_msg["role"] != "user":
            raise HTTPException(status_code=400, detail="Only user messages can be edited and resent.")
        truncated_candidates = db.truncate_messages_from_rowid(conversation_id, rowid, inclusive=True)

    history_messages = db.get_messages(conversation_id)
    is_first_message = len(history_messages) == 0

    user_msg = db.add_message(
        conversation_id,
        "user",
        user_text,
        attachments=attachments,
    )

    if truncated_candidates:
        _cleanup_uploads(truncated_candidates)

    new_title = conv["title"]
    if is_first_message and conv["title"] == "New chat":
        new_title = derive_title(user_text, attachments)

    updated_conv = db.update_conversation(
        conversation_id,
        title=new_title,
        model=model,
        system_instruction=system_instruction,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        update_max_output_tokens="max_output_tokens" in fields_set,
        touch_updated_at=True,
    ) or conv

    return _stream_gemini_sse(
        request=request,
        conversation_id=conversation_id,
        api_key=api_key,
        model=model,
        history_messages=history_messages,
        user_text=user_text,
        user_attachments=attachments,
        system_instruction=system_instruction,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        initial_events=[("meta", {"conversation": updated_conv, "user_message": user_msg})],
    )


@app.post("/api/conversations/{conversation_id}/regenerate")
async def regenerate_stream(
    conversation_id: str,
    body: RegenerateRequest,
    request: Request,
    x_gemini_api_key: str | None = Header(default=None),
) -> StreamingResponse:
    conv = db.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    api_key = resolve_api_key(x_gemini_api_key)
    if not api_key:
        raise HTTPException(
            status_code=400,
            detail="Missing Gemini API key. Open Settings to paste your key or configure GEMINI_API_KEY in .env.",
        )

    messages = db.get_messages(conversation_id)
    if not messages:
        raise HTTPException(status_code=400, detail="No messages to regenerate.")

    if body.target_message_id:
        found = db.get_message_with_rowid(conversation_id, body.target_message_id)
        if not found:
            raise HTTPException(status_code=404, detail="Target message not found.")
        target_msg, target_rowid = found
        # Locate the user message right before the targeted model response
        target_idx = next((i for i, m in enumerate(messages) if m["id"] == target_msg["id"]), -1)
        if target_idx <= 0 or target_msg["role"] != "model":
            raise HTTPException(status_code=400, detail="Can only regenerate an assistant reply.")
        user_msg = messages[target_idx - 1]
        if user_msg["role"] != "user":
            raise HTTPException(status_code=400, detail="No preceding user message found for regeneration.")
        history_messages = messages[: target_idx - 1]
        removed = db.truncate_messages_from_rowid(conversation_id, target_rowid, inclusive=True)
        _cleanup_uploads(removed)
    else:
        # Regenerate from the latest user message
        last_user_idx = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "user"), -1)
        if last_user_idx == -1:
            raise HTTPException(status_code=400, detail="No user message found to regenerate from.")
        user_msg = messages[last_user_idx]
        history_messages = messages[:last_user_idx]
        if last_user_idx + 1 < len(messages):
            next_msg = messages[last_user_idx + 1]
            found = db.get_message_with_rowid(conversation_id, next_msg["id"])
            if found:
                removed = db.truncate_messages_from_rowid(conversation_id, found[1], inclusive=True)
                _cleanup_uploads(removed)

    fields_set = body.model_fields_set
    model = (body.model or conv["model"] or DEFAULT_MODEL).strip()
    system_instruction = conv["system_instruction"] if "system_instruction" not in fields_set or body.system_instruction is None else body.system_instruction.strip()
    temperature = conv["temperature"] if body.temperature is None else body.temperature
    max_output_tokens = body.max_output_tokens if "max_output_tokens" in fields_set else conv["max_output_tokens"]

    updated_conv = db.update_conversation(
        conversation_id,
        model=model,
        system_instruction=system_instruction,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        update_max_output_tokens="max_output_tokens" in fields_set,
        touch_updated_at=True,
    ) or conv

    return _stream_gemini_sse(
        request=request,
        conversation_id=conversation_id,
        api_key=api_key,
        model=model,
        history_messages=history_messages,
        user_text=user_msg["content"],
        user_attachments=user_msg.get("attachments") or [],
        system_instruction=system_instruction,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        initial_events=[("meta", {"conversation": updated_conv, "user_message": user_msg})],
    )


if FRONTEND_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index() -> Response:
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.is_file():
        return JSONResponse({"message": "Frontend not found. Run from project root."}, status_code=404)
    return FileResponse(index_path, headers={"Cache-Control": "no-cache"})
