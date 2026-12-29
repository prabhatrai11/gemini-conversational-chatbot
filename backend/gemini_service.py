"""Google Gemini API wrapper using the official google-genai SDK."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterator

from .config import CURATED_MODELS, UPLOAD_DIR

STORED_NAME_RE = re.compile(r"^[a-f0-9]{32}\.[a-z0-9]{1,8}$")

# Keep individual text file injections bounded so a single huge file won't blow up context
MAX_INLINE_TEXT_CHARS = 120_000


def safe_upload_path(stored_name: str, upload_dir: Path | None = None) -> Path | None:
    """Resolve an uploaded file path safely, preventing path traversal."""
    if not isinstance(stored_name, str) or not STORED_NAME_RE.match(stored_name):
        return None
    base = (upload_dir or UPLOAD_DIR).resolve()
    candidate = (base / stored_name).resolve()
    if candidate.parent != base:
        return None
    return candidate


def format_gemini_error(exc: Exception, api_key: str | None = None) -> str:
    """Convert raw SDK exceptions into clean, actionable messages without leaking secrets."""
    raw = str(exc) or exc.__class__.__name__
    if api_key and api_key in raw:
        raw = raw.replace(api_key, "[REDACTED]")
    lowered = raw.lower()

    if "api_key_invalid" in lowered or "api key not valid" in lowered or "invalid api key" in lowered:
        return "Your Gemini API key appears invalid. Double-check it in Settings or .env."
    if "quota" in lowered or "rate limit" in lowered or "resource_exhausted" in lowered or "429" in lowered:
        return "Gemini API rate limit or quota reached. Please wait a moment and try again, or switch models."
    if "not found" in lowered and "model" in lowered:
        return f"The selected model is unavailable for this API key. Pick another model in Settings. ({raw[:220]})"
    if "permission_denied" in lowered or "403" in lowered:
        return "Permission denied by the Gemini API. Verify your API key restrictions and billing/tier access."
    if "deadline" in lowered or "timed out" in lowered or "timeout" in lowered:
        return "The request to Gemini timed out. Please try again."
    if "connect" in lowered or "network" in lowered or "dns" in lowered:
        return "Could not reach the Gemini API. Check your internet connection and try again."
    return raw[:400]


def derive_title(text: str, attachments: list[dict[str, Any]] | None = None) -> str:
    """Generate a concise conversation title from the first user turn."""
    cleaned = " ".join((text or "").strip().splitlines()).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned and attachments:
        first_name = str(attachments[0].get("name") or "Attachment")
        cleaned = f"File: {first_name}"
    if not cleaned:
        return "New chat"
    if len(cleaned) <= 52:
        return cleaned
    clipped = cleaned[:52].rsplit(" ", 1)[0].strip()
    return (clipped or cleaned[:52]).rstrip(".,;:") + "..."


def _sort_model_key(model: dict[str, Any]) -> tuple[int, str]:
    mid = model["id"].lower()
    if "gemini-helium" in mid:
        rank = 0
    elif "gemini-4-neon" in mid:
        rank = 1
    elif "gemini-4-carbon" in mid:
        rank = 2
    elif "gemini-3.5-flash-lite" in mid:
        rank = 3
    elif "gemini-3.1-flash-lite" in mid:
        rank = 4
    elif "flash" in mid and "image" not in mid and "audio" not in mid and "tts" not in mid:
        rank = 5
    elif "pro" in mid and "image" not in mid:
        rank = 6
    else:
        rank = 10
    return (rank, mid)


class GeminiService:
    """Handles live model discovery and streaming multi-turn chat via google-genai."""

    def _create_client(self, api_key: str) -> Any:
        try:
            from google import genai
        except ImportError as exc:
            raise RuntimeError(
                "The 'google-genai' package is not installed. Run: pip install -r requirements.txt"
            ) from exc
        return genai.Client(api_key=api_key)

    def list_models(self, api_key: str) -> list[dict[str, Any]]:
        """Discover chat-capable Gemini models available to the provided API key."""
        client = self._create_client(api_key)
        seen: set[str] = set()
        models: list[dict[str, Any]] = []

        for item in client.models.list():
            raw_name = getattr(item, "name", "") or ""
            model_id = raw_name.removeprefix("models/").strip()
            if not model_id or model_id in seen:
                continue

            lower_id = model_id.lower()
            if not lower_id.startswith("gemini"):
                continue
            # Filter out non-conversational specialized endpoints when possible
            skip_tokens = ("embedding", "imagen", "veo", "aqa", "tts", "robotics", "computer-use")
            if any(tok in lower_id for tok in skip_tokens):
                continue

            actions = getattr(item, "supported_actions", None)
            if actions is not None and "generateContent" not in actions:
                continue

            display_name = getattr(item, "display_name", None) or model_id
            description = (getattr(item, "description", None) or "").strip()
            seen.add(model_id)
            models.append(
                {
                    "id": model_id,
                    "display_name": display_name,
                    "description": description[:160],
                }
            )

        models.sort(key=_sort_model_key)
        return models or list(CURATED_MODELS)

    @staticmethod
    def _build_parts(
        text: str,
        attachments: list[dict[str, Any]] | None,
        *,
        include_binary_missing_note: bool = False,
        upload_dir: Path | None = None,
    ) -> list[Any]:
        from google.genai import types

        parts: list[Any] = []
        for att in attachments or []:
            kind = att.get("kind")
            name = str(att.get("name") or "attachment")
            mime_type = str(att.get("mime_type") or "application/octet-stream")
            stored_name = str(att.get("stored_name") or "")
            path = safe_upload_path(stored_name, upload_dir=upload_dir)

            if kind in ("image", "pdf"):
                if path and path.is_file():
                    data = path.read_bytes()
                    parts.append(types.Part.from_bytes(data=data, mime_type=mime_type))
                elif include_binary_missing_note:
                    parts.append(types.Part(text=f"[Previously attached {kind}: {name}]"))
            elif kind == "text":
                if path and path.is_file():
                    content = path.read_text(encoding="utf-8", errors="replace")
                    if len(content) > MAX_INLINE_TEXT_CHARS:
                        content = content[:MAX_INLINE_TEXT_CHARS] + "\n...[truncated]..."
                    parts.append(types.Part(text=f"Attached file: {name}\n```\n{content}\n```"))
                elif include_binary_missing_note:
                    parts.append(types.Part(text=f"[Previously attached file: {name}]"))

        if text and text.strip():
            parts.append(types.Part(text=text))
        return parts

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
        """Stream a multi-turn Gemini response, yielding token and usage events."""
        from google.genai import types

        client = self._create_client(api_key)

        history: list[Any] = []
        for msg in history_messages:
            role = msg.get("role")
            if role not in ("user", "model"):
                continue
            parts = self._build_parts(
                msg.get("content") or "",
                msg.get("attachments") if role == "user" else None,
                include_binary_missing_note=True,
                upload_dir=upload_dir,
            )
            if parts:
                history.append(types.Content(role=role, parts=parts))

        current_parts = self._build_parts(
            user_text,
            user_attachments,
            include_binary_missing_note=False,
            upload_dir=upload_dir,
        )
        if not current_parts:
            raise ValueError("Cannot send an empty message with no attachments.")

        config_kwargs: dict[str, Any] = {
            "temperature": max(0.0, min(2.0, float(temperature))),
        }
        if system_instruction and system_instruction.strip():
            config_kwargs["system_instruction"] = system_instruction.strip()
        if max_output_tokens and int(max_output_tokens) > 0:
            config_kwargs["max_output_tokens"] = int(max_output_tokens)

        config = types.GenerateContentConfig(**config_kwargs)
        chat = client.chats.create(model=model, history=history, config=config)

        prompt_tokens: int | None = None
        output_tokens: int | None = None

        response_stream = chat.send_message_stream(message=current_parts)
        for chunk in response_stream:
            usage = getattr(chunk, "usage_metadata", None)
            if usage is not None:
                p_tok = getattr(usage, "prompt_token_count", None)
                c_tok = getattr(usage, "candidates_token_count", None)
                if p_tok is not None:
                    prompt_tokens = int(p_tok)
                if c_tok is not None:
                    output_tokens = int(c_tok)

            text = ""
            try:
                text = chunk.text or ""
            except ValueError:
                text = ""

            if text:
                yield {"type": "token", "text": text}

        yield {
            "type": "done",
            "prompt_tokens": prompt_tokens,
            "output_tokens": output_tokens,
        }
