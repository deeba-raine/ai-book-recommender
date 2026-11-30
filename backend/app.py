"""app.py: FastAPI web server wrapping UserHandler facade.

Provides JSON endpoints on 127.0.0.1:8000 (NFR-12), serves the single-file
front end at root, enables CORS, and maintains strict read-only access for the assistant.
"""
import asyncio
import threading
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from typing import Optional, List, Literal

from database_manager import QueryCancelled
from user_handler import UserHandler, InputTooLong
from nlp_chatbot import ChatUnavailable

app = FastAPI(title="AI Book Assistant API", version="1.0.0")

# Enable CORS for file:// access and local clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

handler = UserHandler()


# ---- Request / Response Models -----------------------------------------------
class ProgressRequest(BaseModel):
    isbn: int                      # book id (books.id)
    pages: int
    day: Optional[str] = None


class RateRequest(BaseModel):
    rating: float


class NoteRequest(BaseModel):
    isbn: int
    body: str
    kind: Optional[str] = "note"


class NoteEditRequest(BaseModel):
    body: str


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    query: str
    isbn: Optional[int] = None
    history: Optional[List[ChatMessage]] = None
    similar_isbns: Optional[List[int]] = None


class ChatTranscriptMessage(BaseModel):
    role: Literal["user", "bot", "assistant"]
    text: str
    picks: Optional[List[dict]] = None
    used: Optional[List[str]] = None


class ChatHistoryRequest(BaseModel):
    title: str
    reference: Optional[int] = None
    messages: List[ChatTranscriptMessage]


class SettingsRequest(BaseModel):
    name: Optional[str] = None
    goal: Optional[int] = None
    yearGoal: Optional[int] = None
    favGenres: Optional[List[str]] = None


# ---- Static Frontend Serving -------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def serve_home():
    html_path = Path(__file__).resolve().parent.parent / "frontend" / "public" / "index.html"
    if html_path.exists():
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>AI Book Assistant API Ready</h1><p>index.html not found</p>")


@app.get("/index.html", response_class=HTMLResponse)
async def serve_index():
    return await serve_home()


# ---- API Endpoints: Search & Books (FR-01 to FR-05) -------------------------
@app.get("/api/search")
async def search_books(
    q: str = Query("", max_length=200),
    genre: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    try:
        return handler.execute_search(q, genre, limit, offset)
    except InputTooLong as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/books")
async def list_books(limit: int = Query(200, ge=1, le=2000), offset: int = Query(0, ge=0)):
    return handler.list_books(limit, offset)


@app.get("/api/books/{isbn}")
async def get_book(isbn: int, include_related: bool = Query(True)):
    book = handler.get_book(isbn, include_related)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


# ---- API Endpoints: Progress, Rating, Library (FR-06 to FR-10, FR-16) --------
@app.post("/api/progress")
async def save_progress(req: ProgressRequest):
    try:
        handler.save_reading_progress(req.isbn, req.pages, req.day)
        return {"ok": True, "isbn": req.isbn, "pages": req.pages}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/books/{isbn}/rate")
async def rate_book(isbn: int, req: RateRequest):
    handler.rate_book(isbn, req.rating)
    return {"ok": True, "isbn": isbn, "rating": req.rating}


@app.post("/api/library/add")
async def add_to_library(req: dict):
    isbn = req.get("isbn")
    if isbn is None:
        raise HTTPException(status_code=400, detail="Missing isbn")
    handler.add_to_library(int(isbn))
    return {"ok": True, "isbn": isbn}


@app.delete("/api/library/{isbn}")
async def remove_from_library(isbn: int):
    handler.remove_from_library(isbn)
    return {"ok": True, "isbn": isbn}


@app.post("/api/books/{isbn}/reread")
async def reread_book(isbn: int):
    handler.reread_book(isbn)
    return {"ok": True, "isbn": isbn}


@app.get("/api/library")
async def get_my_library():
    return handler.get_my_library()


# ---- API Endpoints: Notes (FR-17, FR-31) -------------------------------------
@app.post("/api/notes")
async def add_note(req: NoteRequest):
    try:
        created = handler.append_note(req.isbn, req.body, req.kind or "note")
        return {"ok": True, "note": created}
    except (ValueError, InputTooLong) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/api/notes/{note_id}")
async def edit_note(note_id: int, req: NoteEditRequest):
    try:
        handler.edit_note(note_id, req.body)
        return {"ok": True, "id": note_id}
    except InputTooLong as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/notes/{note_id}")
async def delete_note(note_id: int):
    handler.delete_note(note_id)
    return {"ok": True, "id": note_id}


# ---- API Endpoints: Dashboard & Recommendations (FR-23, FR-25) ---------------
_dashboard_requests = {}
_dashboard_requests_lock = threading.Lock()


async def _watch_disconnect(request, cancel_event):
    while True:
        message = await request.receive()
        if message["type"] == "http.disconnect":
            cancel_event.set()
            return


async def _get_dashboard(request, genre, limit, offset, request_id=""):
    cancel_event = threading.Event()
    if request_id:
        with _dashboard_requests_lock:
            _dashboard_requests[request_id] = cancel_event
    disconnect_task = asyncio.create_task(_watch_disconnect(request, cancel_event))
    task = asyncio.create_task(run_in_threadpool(
        handler.get_dashboard_data, genre, limit, offset, cancel_event=cancel_event))
    try:
        return await task
    except QueryCancelled:
        return Response(status_code=499)
    finally:
        cancel_event.set()
        disconnect_task.cancel()
        try:
            await disconnect_task
        except asyncio.CancelledError:
            pass
        if request_id:
            with _dashboard_requests_lock:
                if _dashboard_requests.get(request_id) is cancel_event:
                    del _dashboard_requests[request_id]


@app.post("/api/dashboard/{request_id}/cancel")
async def cancel_dashboard_request(request_id: str):
    with _dashboard_requests_lock:
        cancel_event = _dashboard_requests.get(request_id)
    if cancel_event is not None:
        cancel_event.set()
    return {"cancelled": cancel_event is not None}


@app.get("/api/dashboard")
async def get_dashboard(request: Request, genre: str = "", limit: int = 4, offset: int = 0,
                        request_id: str = ""):
    return await _get_dashboard(request, genre, limit, offset, request_id)


@app.get("/api/recommendations")
async def get_recommendations(request: Request, genre: str = "", limit: int = 8, offset: int = 0,
                              request_id: str = ""):
    return await _get_dashboard(request, genre, limit, offset, request_id)


# ---- API Endpoints: Settings & Log (FR-12, FR-13, FR-37) ---------------------
@app.get("/api/settings")
async def get_settings():
    return handler.get_settings()


@app.post("/api/settings")
async def save_settings(req: SettingsRequest):
    handler.save_settings(req.model_dump(exclude_unset=True))
    return {"ok": True}


@app.get("/api/chats")
async def get_chats():
    return handler.get_chats()


@app.post("/api/chats")
async def create_chat(req: ChatHistoryRequest):
    chat_id = handler.save_chat(
        None, req.title, req.reference,
        [message.model_dump(exclude_none=True) for message in req.messages],
    )
    return {"id": str(chat_id)}


@app.put("/api/chats/{chat_id}")
async def update_chat(chat_id: int, req: ChatHistoryRequest):
    handler.save_chat(
        chat_id, req.title, req.reference,
        [message.model_dump(exclude_none=True) for message in req.messages],
    )
    return {"id": str(chat_id)}


@app.delete("/api/chats")
async def delete_chats():
    handler.clear_chats()
    return {"ok": True}


@app.get("/api/reading-log")
async def get_reading_log():
    return handler.get_reading_log()


@app.post("/api/reading-log")
async def log_reading_day(req: dict):
    day = req.get("day")
    pages = req.get("pages")
    if not day or pages is None:
        raise HTTPException(status_code=400, detail="Missing day or pages")
    handler.log_pages_for_day(day, pages)
    return {"ok": True, "day": day, "pages": pages}


# ---- API Endpoint: Assistant (READ ONLY, FR-40, NFR-13) ----------------------
@app.post("/api/chat")
def chat_assistant(req: ChatRequest):
    try:
        history = [
            {"role": message.role, "content": message.content}
            for message in req.history or []
        ]
        return handler.submit_chat_query(req.query, req.isbn, history, req.similar_isbns)
    except InputTooLong as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ChatUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))


# Serve styles.css and script.js next to index.html. Mounted last so API routes win.
PUBLIC_DIR = Path(__file__).resolve().parent.parent / "frontend" / "public"
app.mount("/", StaticFiles(directory=PUBLIC_DIR), name="frontend")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
