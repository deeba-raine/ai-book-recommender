"""user_handler.py: Structural pattern, Facade (Design Pattern 2).

The UI only ever talks to UserHandler (FR-30). It validates input, then
coordinates the database, NLP and recommendation subsystems.

Books are keyed by the integer books.id from schema.sql. The front end still
reads that key from a field called "isbn", so every book sent to the UI carries
isbn = str(id) as well as id.
"""
import json
import re
from datetime import date

from database_manager import DatabaseManager, normalize_tags
from recommendation_engine import (RecommendationEngine, SearchBasedStrategy,
                                   DashboardStrategy)

# nlp integration
from nlp_chatbot import BookNLPChatbot, keywords

MAX_CHARS = 3000                       # Boundary 5, NFR-07

# library.state codes (see schema.sql)
STATE_UNSTARTED, STATE_IN_PROGRESS, STATE_FINISHED, STATE_UNFINISHED, STATE_RATED = range(5)

BOOK_COLUMNS = ("SELECT b.*, l.state AS state, l.progress AS progress, "
                "l.rating AS rating, l.startDate AS startDate "
                "FROM books b LEFT JOIN library l ON l.id = b.id ")


class InputTooLong(ValueError):
    pass


def clean(text):
    if not text:
        return ""
    if len(text) > MAX_CHARS:
        raise InputTooLong(f"Input is limited to {MAX_CHARS} characters")
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(text)).strip()


def _split(text):
    return [t.strip() for t in (text or "").split(",") if t.strip()]


def _status(state):
    if state is None or state < 0:
        return "none"
    if state == STATE_IN_PROGRESS:
        return "progress"
    if state in (STATE_FINISHED, STATE_RATED):
        return "finished"
    return "unread"


def to_book(row):
    """Convert a books row (optionally joined with library) into the UI's shape."""
    d = dict(row)
    year = (d.get("publDate") or "")[:4]
    tags = _split(d.get("tags"))
    out = {
        "id": d["id"],
        "isbn": str(d["id"]),                 # UI routing key, same value as id
        "title": d["title"],
        "author": d["author"],
        "publisher": d.get("publisher") or "",
        "year": int(year) if year.isdigit() else None,
        "pages": d.get("pages"),
        "avg": d.get("avgRating") or 0,
        "genres": tags,
        "themes": tags,
        "desc": d.get("descr") or "",
        "cover": d.get("cover") or "",
        "series": _split(d.get("series")),
        "language": d.get("language") or "",
        "isEBook": bool(d.get("isEBook")),
        "status": _status(d.get("state")),
        "progress": d.get("progress") or 0,
        "rating": d.get("rating") or 0,
        "started": d.get("startDate") if d.get("state") is not None else None,
        "finished": None,                     # schema has no finish date
    }
    return out


class UserHandler:
    def __init__(self, db_path="books.db", llm=None):
        self.db = DatabaseManager.get_instance(db_path)
        self.engine = RecommendationEngine(DashboardStrategy(self.db))
        self.nlp_bot = BookNLPChatbot(db_path)
        # llm(prompt) -> text. Tests pass a stub; otherwise Groq answers.
        self.llm = llm or self.nlp_bot.generate_reply

    # ---- books list & search (FR-01, FR-02, FR-04, FR-05) --------------------
    def list_books(self, limit=200, offset=0):
        rows = self.db.query(BOOK_COLUMNS + "ORDER BY b.id LIMIT ? OFFSET ?", (limit, offset))
        return [to_book(r) for r in rows]

    def execute_search(self, query="", genre="", limit=50, offset=0):
        q = clean(query)[:200]
        terms = ' '.join('"' + w.replace('"', '') + '"*' for w in q.split())
        tag = f"%,{genre},%"
        fetch_limit = limit + 1
        if terms and genre:
            rows = self.db.query(BOOK_COLUMNS + "JOIN books_fts ON books_fts.rowid = b.id WHERE books_fts MATCH ? AND ',' || b.tags || ',' LIKE ? ORDER BY rank LIMIT ? OFFSET ?", (terms, tag, fetch_limit, offset))
        elif terms:
            rows = self.db.query(BOOK_COLUMNS + "JOIN books_fts ON books_fts.rowid = b.id WHERE books_fts MATCH ? ORDER BY rank LIMIT ? OFFSET ?", (terms, fetch_limit, offset))
        elif genre:
            rows = self.db.query(BOOK_COLUMNS + "WHERE ',' || b.tags || ',' LIKE ? ORDER BY b.id LIMIT ? OFFSET ?", (tag, fetch_limit, offset))
        else:
            rows = self.db.query(BOOK_COLUMNS + "ORDER BY b.id LIMIT ? OFFSET ?", (fetch_limit, offset))
        has_more = len(rows) > limit
        rows = rows[:limit]
        results = [to_book(r) for r in rows]

        more = []
        if results:
            top_author = results[0]["author"]
            more = [to_book(r) for r in self.db.query(
                BOOK_COLUMNS + "WHERE b.author = ? LIMIT 5", (top_author,))]
        return {"results": results, "more_by_author": more, "has_more": has_more}

    # ---- book details (FR-03, FR-04, FR-05) ----------------------------------
    def get_book(self, book_id, include_related=True):
        rows = self.db.query(BOOK_COLUMNS + "WHERE b.id = ?", (book_id,))
        if not rows:
            return None
        book = to_book(rows[0])

        book["notes"] = self._notes(book_id)
        if include_related:
            book["more_by_author"] = [to_book(r) for r in self.db.query(
                BOOK_COLUMNS + "WHERE b.author = ? AND b.id != ? LIMIT 6",
                (book["author"], book_id))]

            similar_ids = [int(x) for x in _split(rows[0]["similar"]) if x.isdigit()][:6]
            book["similar"] = []
            if similar_ids:
                marks = ",".join("?" * len(similar_ids))
                book["similar"] = [to_book(r) for r in self.db.query(
                    BOOK_COLUMNS + f"WHERE b.id IN ({marks})", tuple(similar_ids))]
        else:
            book["more_by_author"] = []
            book["similar"] = []
        return book

    def _notes(self, book_id):
        rows = self.db.query(
            "SELECT id, kind AS type, body AS text, created_on AS at "
            "FROM notes WHERE book_id = ? ORDER BY id ASC", (book_id,))
        return [dict(r) for r in rows]

    # ---- progress (FR-06 to FR-10) -------------------------------------------
    def save_reading_progress(self, book_id, pages, day=None):
        if pages < 0:
            raise ValueError("Pages cannot be negative")
        log_day = day or date.today().isoformat()
        self.db.save_progress(book_id, pages, log_day)

    # ---- ratings (FR-16) -----------------------------------------------------
    def rate_book(self, book_id, rating):
        rating = max(0.0, min(5.0, round(float(rating) * 2) / 2))
        existing = self.db.query("SELECT id FROM library WHERE id = ?", (book_id,))
        if not existing:
            # Rating an unshelved book adds it to the library as Rated
            total = self.db.query("SELECT pages FROM books WHERE id = ?", (book_id,))
            pages = total[0]["pages"] if total else 0
            self.db.execute(
                "INSERT INTO library (id, state, rating, progress, startDate) VALUES (?, ?, ?, ?, ?)",
                (book_id, STATE_RATED, rating, pages, date.today().isoformat())
            )
        else:
            self.db.execute("UPDATE library SET rating = ? WHERE id = ?", (rating, book_id))

    # ---- library actions (FR-06, FR-38, FR-39) -------------------------------
    def add_to_library(self, book_id):
        self.db.execute(
            "INSERT INTO library (id, state, rating, progress, startDate) VALUES (?, ?, 0, 0, ?) "
            "ON CONFLICT(id) DO UPDATE SET state = excluded.state, progress = 0",
            (book_id, STATE_UNSTARTED, date.today().isoformat())
        )

    def remove_from_library(self, book_id):
        self.db.execute("DELETE FROM library WHERE id = ?", (book_id,))

    def reread_book(self, book_id):
        self.db.execute(
            "UPDATE library SET state = ?, progress = 0, startDate = ? WHERE id = ?",
            (STATE_IN_PROGRESS, date.today().isoformat(), book_id)
        )

    # ---- notes (FR-17, FR-31) ------------------------------------------------
    def append_note(self, book_id, body, kind="note"):
        clean_body = clean(body)
        if not clean_body:
            raise ValueError("Note text cannot be empty")
        # Check the book first so a bad id gives a readable 400, not a raw IntegrityError (500)
        if not self.db.query("SELECT id FROM books WHERE id = ?", (book_id,)):
            raise ValueError("Book not found")
        today_str = date.today().isoformat()
        note_id = self.db.execute(
            "INSERT INTO notes (book_id, kind, body, created_on) VALUES (?, ?, ?, ?)",
            (book_id, kind, clean_body, today_str)
        )
        return {"id": note_id, "isbn": str(book_id), "kind": kind, "body": clean_body, "created_on": today_str}

    def edit_note(self, note_id, body):
        clean_body = clean(body)
        self.db.execute("UPDATE notes SET body = ? WHERE id = ?", (clean_body, note_id))

    def delete_note(self, note_id):
        self.db.execute("DELETE FROM notes WHERE id = ?", (note_id,))

    # ---- dashboard / recommendations (FR-23, FR-25) --------------------------
    def get_dashboard_data(self, genre="", limit=4, offset=0, cancel_event=None):
        engine = RecommendationEngine(DashboardStrategy(self.db, cancel_event))
        recs = engine.get_recommendations({"limit": limit, "offset": offset, "genre": genre})
        return [dict(to_book(r), match=r["match"], why=r["why"]) for r in recs]

    # ---- my library view (FR-33, FR-34) --------------------------------------
    def get_my_library(self):
        rows = self.db.query(BOOK_COLUMNS + "WHERE l.id IS NOT NULL ORDER BY l.rowid DESC")
        items = []
        for r in rows:
            d = to_book(r)
            d["notes"] = self._notes(d["id"])
            items.append(d)
        return items

    # ---- settings & reading log (FR-12, FR-13, FR-37) ------------------------
    def get_settings(self):
        rows = self.db.query("SELECT key, value FROM settings")
        s = {r["key"]: r["value"] for r in rows}
        return {
            "name": s.get("display_name", "Reader"),
            "goal": int(s.get("daily_goal", 40)),
            "yearGoal": int(s.get("yearly_goal", 12)),
            "favGenres": [g.strip() for g in s.get("fav_genres", "").split(",") if g.strip()],
            "saved": {
                "name": "display_name" in s,
                "goal": "daily_goal" in s,
                "yearGoal": "yearly_goal" in s,
                "favGenres": "fav_genres" in s,
            },
        }

    def save_settings(self, data):
        if "name" in data:
            self.db.execute("INSERT INTO settings (key, value) VALUES ('display_name', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (clean(data["name"]),))
        if "goal" in data:
            self.db.execute("INSERT INTO settings (key, value) VALUES ('daily_goal', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(int(data["goal"])),))
        if "yearGoal" in data:
            self.db.execute("INSERT INTO settings (key, value) VALUES ('yearly_goal', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(int(data["yearGoal"])),))
        if "favGenres" in data:
            val = ",".join(data["favGenres"])
            self.db.execute("INSERT INTO settings (key, value) VALUES ('fav_genres', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (val,))

    def get_chats(self):
        rows = self.db.query(
            "SELECT id, title, reference, transcript FROM chats ORDER BY id DESC")
        chats = []
        for row in rows:
            try:
                messages = json.loads(row["transcript"])
            except json.JSONDecodeError:
                messages = [{"role": "bot", "text": row["transcript"]}]
            if not isinstance(messages, list):
                messages = [{"role": "bot", "text": row["transcript"]}]
            chats.append({
                "id": str(row["id"]),
                "title": row["title"],
                "bookIsbn": str(row["reference"]) if row["reference"] is not None else None,
                "messages": messages,
            })
        return chats

    def save_chat(self, chat_id, title, reference, messages):
        transcript = json.dumps(messages, ensure_ascii=False)
        values = (clean(title)[:80] or "Conversation", reference, transcript)
        if chat_id is None:
            return self.db.execute(
                "INSERT INTO chats (startDate, title, reference, transcript) "
                "VALUES (?, ?, ?, ?)",
                (date.today().isoformat(), *values),
            )
        self.db.execute(
            "UPDATE chats SET title = ?, reference = ?, transcript = ? WHERE id = ?",
            (*values, int(chat_id)),
        )
        return int(chat_id)

    def clear_chats(self):
        self.db.execute("DELETE FROM chats")

    def get_reading_log(self):
        rows = self.db.query("SELECT day, pages FROM reading_log")
        return {r["day"]: r["pages"] for r in rows}

    def log_pages_for_day(self, day, pages):
        self.db.execute(
            "INSERT INTO reading_log (day, pages) VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET pages = excluded.pages",
            (day, int(pages))
        )

    # ---- assistant: READ ONLY (FR-27, FR-28, FR-29, NFR-13, FR-40) -----------
    def submit_chat_query(self, query, book_id=None, history=None, related_book_ids=None):
        query = clean(query)
        # Assistant has strictly READ-ONLY database access (FR-40, NFR-13)
        context = []
        if book_id is not None:
            context = self.db.query(
                "SELECT id, title, author, tags, descr, similar FROM books WHERE id = ?",
                (book_id,))

        library = self.db.query(
            "SELECT b.title, b.author, l.state, l.progress, l.rating, b.pages "
            "FROM library l JOIN books b ON b.id = l.id ORDER BY l.rowid DESC LIMIT 20")
        wants_recommendations = re.search(
            r"recommend|suggest|what should i read|books like|similar|surprise", query, re.I)
        picks = []
        if wants_recommendations:
            library_ids = {
                row["id"] for row in self.db.query("SELECT id FROM library")
            }
            similar_request = re.search(
                r"\bsimilar\b|\bbooks like\b|\bsomething like\b|\blike this book\b|\blike this one\b",
                query, re.I)
            candidates = []
            if similar_request and context:
                book = context[0]
                related_ids = []
                for value in (related_book_ids or []) + _split(book.get("similar")):
                    if str(value).isdigit():
                        related_id = int(value)
                        if related_id > 0 and related_id != book_id and related_id not in related_ids:
                            related_ids.append(related_id)
                    if len(related_ids) == 20:
                        break
                if related_ids:
                    marks = ",".join("?" for _ in related_ids)
                    related = self.db.query(
                        BOOK_COLUMNS + f"WHERE b.id IN ({marks})", tuple(related_ids))
                    by_id = {row["id"]: row for row in related}
                    candidates.extend(by_id[id_] for id_ in related_ids if id_ in by_id)

                if len(candidates) < 3:
                    tags = sorted(normalize_tags(book.get("tags")))
                    if tags:
                        marks = ",".join("?" for _ in tags)
                        candidates.extend(self.db.query(
                            BOOK_COLUMNS + "JOIN book_tags bt ON bt.book_id = b.id "
                            f"WHERE bt.tag IN ({marks}) AND b.id != ? AND b.author != ? "
                            "GROUP BY b.id ORDER BY COUNT(DISTINCT bt.tag) DESC, "
                            "b.avgRating DESC, b.id LIMIT 20",
                            tuple(tags) + (book_id, book["author"])))
            else:
                search_text = query
                if context:
                    book = context[0]
                    search_text += " " + " ".join(
                        str(book.get(field) or "") for field in ("title", "tags", "descr"))
                self.engine.set_strategy(SearchBasedStrategy(self.db))
                candidates = self.engine.get_recommendations(
                    {"query": " ".join(keywords(search_text))})
            picks = [
                book for book in candidates
                if book["id"] not in library_ids and book["id"] != book_id
            ][:3]

        recent_history = "\n".join(
            f"{'Reader' if message['role'] == 'user' else 'Assistant'}: "
            f"{clean(message['content'])}"
            for message in (history or [])[-8:]
        )
        prompt = (
            "The reader may discuss the current book even when no app book-list matches are supplied.\n"
            f"Current book context (from the app's database): {context}\n"
            f"Reader's library: {library}\n"
            f"App book-list matches (from this app's database): "
            f"{picks if wants_recommendations else 'Not searched; no recommendation requested.'}\n"
            f"Recent conversation:\n{recent_history or '(no earlier turns)'}\n"
            f"Question: {query}"
        )
        raw_llm = self.llm(prompt)

        if raw_llm and raw_llm != "Local model not running.":
            answer = clean(raw_llm)
        else:
            if picks:
                answer = f"Here are {len(picks)} great recommendations based on your favorite shelves (＾▽＾):"
            elif context:
                b = context[0]
                answer = f"{b['title']} by {b['author']} (っ˘ω˘ς). Ask me about its plot or say 'suggest something similar' (◕‿◕)!"
            elif re.search(r"hello|hi|hey", query, re.I):
                answer = "Hello there! (◕‿◕) Ready to find your next great read or chat about your notes? (ง •̀_•́)ง"
            else:
                answer = "I can answer questions about your books, notes, and reading habits, and suggest new books whenever you ask (◕‿◕)b. Try 'suggest a short mystery' or 'what have I finished?' (っ˘ω˘ς)"

        used = []
        if library:
            used.append("Your reading library")
        if any(book["rating"] for book in library):
            used.append("Your ratings")
        if context:
            used.append("Book summary")
        if picks:
            used.append("Books from this app")

        return {
            "text": answer,
            "picks": [{"isbn": str(p["id"]), "why": p.get("why", "Recommended based on themes")} for p in picks],
            "used": used
        }
