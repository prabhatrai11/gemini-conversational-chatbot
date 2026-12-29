"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

FRONTEND_DIR = BASE_DIR / "frontend"
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data"))).resolve()
DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / "chatbot.db"))).resolve()
UPLOAD_DIR = (DATA_DIR / "uploads").resolve()

DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-helium").strip() or "gemini-helium"
DEFAULT_SYSTEM_INSTRUCTION = os.getenv(
    "GEMINI_SYSTEM_INSTRUCTION",
    "You are a helpful, clear, and concise AI assistant.",
).strip()

HOST = os.getenv("HOST", "127.0.0.1").strip() or "127.0.0.1"
PORT = int(os.getenv("PORT", "8000"))

try:
    MAX_UPLOAD_MB = max(1, min(50, int(os.getenv("MAX_UPLOAD_MB", "10"))))
except ValueError:
    MAX_UPLOAD_MB = 10
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_ATTACHMENTS_PER_MESSAGE = 5

PLACEHOLDER_KEYS = {
    "",
    "your_gemini_api_key_here",
    "your_api_key_here",
    "replace_me",
}

CURATED_MODELS = [
    {
        "id": "gemini-helium",
        "display_name": "Gemini Helium",
        "description": "Fast, token-efficient default for everyday chat and coding",
    },
    {
        "id": "gemini-4-neon",
        "display_name": "Gemini 4 Neon",
        "description": "Frontier intelligence with fast task completion",
    },
    {
        "id": "gemini-4-carbon",
        "display_name": "Gemini 4 Carbon",
        "description": "Strongest reasoning model for complex analysis and coding",
    },
    {
        "id": "gemini-3.5-flash-lite",
        "display_name": "Gemini 3.5 Flash-Lite",
        "description": "Fast, low-cost model for high-throughput chat",
    },
    {
        "id": "gemini-3.1-flash-lite",
        "display_name": "Gemini 3.1 Flash-Lite",
        "description": "Lightweight model for quick everyday replies",
    },
]

ALLOWED_IMAGE_TYPES: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}

ALLOWED_BINARY_DOC_TYPES: dict[str, str] = {
    "application/pdf": "pdf",
}

ALLOWED_TEXT_EXTENSIONS: set[str] = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".xml",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".log",
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".sql",
    ".sh",
    ".bat",
    ".ps1",
    ".java",
    ".kt",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".cs",
    ".go",
    ".rs",
    ".rb",
    ".php",
    ".r",
    ".swift",
}


def get_server_api_key() -> str | None:
    """Return the configured server GEMINI_API_KEY, ignoring placeholder values."""
    # Re-check .env softly in case user edited it before restarting isn't needed;
    # env vars remain authoritative during process lifetime.
    key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if key.lower() in PLACEHOLDER_KEYS:
        return None
    return key


def resolve_api_key(override_key: str | None = None) -> str | None:
    """Resolve the active Gemini API key from request header or server environment."""
    if override_key:
        cleaned = override_key.strip()
        if cleaned and cleaned.lower() not in PLACEHOLDER_KEYS:
            return cleaned
    return get_server_api_key()


def ensure_directories() -> None:
    """Ensure local data and upload directories exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
