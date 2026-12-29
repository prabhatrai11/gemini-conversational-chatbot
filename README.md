# Gemini Conversational Chatbot

A full-stack conversational AI chatbot powered by the official **Google Gemini API (`google-genai`)**, **FastAPI**, **SQLite**, and a responsive single-page **HTML/CSS/JS** frontend with real-time streaming.

## Features

- **Real-time streaming responses** via Server-Sent Events (SSE) with a Stop button
- **Persistent multi-turn conversations** stored locally in SQLite (`data/chatbot.db`)
- **Live Gemini model discovery** (automatically lists models enabled on your API key, plus custom model ID override)
- **Flexible API key handling**:
  - Set `GEMINI_API_KEY` in `.env` on the backend (recommended for permanent local use), **or**
  - Paste a key directly in the web UI **Settings** modal (kept only in the current browser tab's `sessionStorage` and sent via `X-Gemini-Api-Key`, never written to SQLite)
- **Multimodal & file attachments**: upload or drag-and-drop images (`PNG`, `JPG`, `WEBP`, `GIF`), `PDF`s, and text/code files (`.py`, `.js`, `.md`, `.csv`, `.json`, etc.)
- **Rich chat controls**: Edit & resend any user turn, regenerate assistant replies, copy full messages or code blocks, token usage display
- **Conversation management**: search across titles and message contents, inline rename, grouped history (`Today`, `Yesterday`, `Previous 7 Days`, `Older`), delete individual chats or clear all
- **Export chats** as Markdown (`.md`) or JSON (`.json`)
- **Safe offline-ready Markdown rendering** (HTML-escaped before formatting; headings, lists, tables, blockquotes, links, fenced code blocks)
- **Customization & polish**: system instruction presets, temperature slider, max output tokens, dark/light theme toggle, responsive mobile drawer, keyboard shortcut (`Ctrl+K` for New Chat)

## Project Structure

```text
.
├── backend/
│   ├── config.py           # Environment config, upload rules, model fallbacks
│   ├── database.py         # SQLite schema & CRUD operations (WAL + FK enabled)
│   ├── gemini_service.py   # google-genai client, live models, streaming chat
│   └── main.py             # FastAPI REST/SSE API & static frontend serving
├── frontend/
│   ├── index.html          # SPA layout & modals
│   ├── styles.css          # Dark/light design system & responsive styling
│   ├── markdown.js         # Safe zero-dependency Markdown renderer
│   └── app.js              # Chat state, SSE streaming, uploads, settings
├── tests/
│   └── test_backend.py     # Backend API & database unit tests
├── .env.example            # Environment template
├── requirements.txt        # Python dependencies
├── run.py                  # Server entry point
└── start.ps1               # One-command Windows setup & launch script
```

## Quick Start (Windows PowerShell)

### Option 1: One-command script

```powershell
.\start.ps1
```

### Option 2: Manual setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` and set your key from [Google AI Studio](https://aistudio.google.com/apikey):

```env
GEMINI_API_KEY=your_actual_key_here
GEMINI_MODEL=gemini-helium
```

Run the server:

```powershell
.\.venv\Scripts\python.exe run.py
```

Open **http://127.0.0.1:8000** in your browser. Interactive OpenAPI docs are available at **http://127.0.0.1:8000/docs**.

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## API Overview

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/health` | Health check |
| `GET` | `/api/config` | Public defaults & whether `.env` API key is set |
| `GET` | `/api/models` | Live Gemini models (`?strict=1` to verify key) |
| `POST` | `/api/uploads` | Upload image, PDF, or text/code attachment |
| `GET` | `/api/uploads/{stored_name}` | Safely serve uploaded attachment |
| `GET` | `/api/conversations?q=...` | List / search conversations |
| `POST` | `/api/conversations` | Create a conversation |
| `GET` | `/api/conversations/{id}` | Get conversation metadata and messages |
| `PATCH` | `/api/conversations/{id}` | Update title, model, system prompt, temperature, token limit |
| `DELETE` | `/api/conversations/{id}` | Delete conversation and unreferenced uploads |
| `DELETE` | `/api/conversations` | Clear all conversations and uploads |
| `GET` | `/api/conversations/{id}/export?format=md\|json` | Export conversation |
| `POST` | `/api/conversations/{id}/chat` | Stream Gemini response (SSE); supports `edit_message_id` |
| `POST` | `/api/conversations/{id}/regenerate` | Regenerate assistant reply (SSE) |

## Security Notes

- Keep `.env`, `data/`, and `*.db` out of version control (already listed in `.gitignore`).
- The server never returns or logs your Gemini API key.
- Uploaded files are saved under random UUID filenames, checked against strict path traversal rules, and served with `X-Content-Type-Options: nosniff`.

## License

This project is licensed under the [MIT License](LICENSE).
