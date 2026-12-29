"""Launch the Gemini Conversational Chatbot server."""

import uvicorn

from backend.config import HOST, PORT

if __name__ == "__main__":
    print(f"Starting Gemini Conversational Chatbot at http://{HOST}:{PORT}")
    uvicorn.run("backend.main:app", host=HOST, port=PORT, reload=False)
