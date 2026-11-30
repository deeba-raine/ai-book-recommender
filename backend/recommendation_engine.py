"""recommendation_engine.py: Behavioral pattern, Strategy (Design Pattern 3).

RecommendationEngine is the context. Each algorithm is its own class that
implements recommend(context), so strategies swap at runtime (FR-21, NFR-09).
"""
from abc import ABC, abstractmethod

RECOMMENDATION_CANDIDATE_LIMIT = 1000


class RecommendationStrategy(ABC):
    """Common interface every algorithm implements."""

    @abstractmethod
    def recommend(self, context):
        """Return a list of book dicts, best match first."""


class SearchBasedStrategy(RecommendationStrategy):
    """FR-22: theme, keyword and author matches straight from SQLite."""

    def __init__(self, db):
        self.db = db

    def recommend(self, context):
        terms = ' '.join('"' + w.replace('"', '') + '"*' for w in context.get("query", "")[:200].split())
        genre = context.get("genre", "")
        tag = f"%,{genre},%"
        if terms and genre:
            return self.db.query(
                "SELECT b.* FROM books_fts JOIN books b ON b.id = books_fts.rowid "
                "WHERE books_fts MATCH ? AND ',' || b.tags || ',' LIKE ? ORDER BY rank LIMIT 50", (terms, tag))
        if terms:
            return self.db.query(
                "SELECT b.* FROM books_fts JOIN books b ON b.id = books_fts.rowid "
                "WHERE books_fts MATCH ? ORDER BY rank LIMIT 50", (terms,))
        if genre:
            return self.db.query("SELECT * FROM books WHERE ',' || tags || ',' LIKE ? LIMIT 50", (tag,))
        return self.db.query("SELECT * FROM books LIMIT 50")


class DashboardStrategy(RecommendationStrategy):
    """FR-23: rank unread books by overlap with highly rated books."""

    def __init__(self, db):
        self.db = db

    def recommend(self, context):
        liked = self.db.query(
            "SELECT b.tags FROM library l JOIN books b ON b.id = l.id "
            "WHERE l.rating >= 4")
        tag_counts = {}
        for row in liked:
            for tag in (row["tags"] or "").split(","):
                tag = tag.strip().lower()
                if tag:
                    tag_counts[tag] = tag_counts.get(tag, 0) + 1
        wanted = set(tag_counts)

        # Favorite genres from settings
        fav_rows = self.db.query("SELECT value FROM settings WHERE key = 'fav_genres'")
        fav_genres = [g.strip().lower() for g in fav_rows[0]["value"].split(",")] if fav_rows and fav_rows[0]["value"] else []

        # Fetch a bounded set for likely genres before applying personalized scoring.
        limit, offset = context.get("limit", 4), context.get("offset", 0)
        fav_genres = {g for g in fav_genres if g}
        g = context.get("genre", "").strip().lower()
        preferences = ([g] if g else sorted(fav_genres) + sorted(
            wanted - fav_genres, key=lambda tag: (-tag_counts[tag], tag)))
        preferences = preferences[:10]
        candidates = {}

        if preferences:
            per_tag_limit = max(1, RECOMMENDATION_CANDIDATE_LIMIT // len(preferences))
            for tag in preferences:
                rows = self.db.query(
                    "SELECT b.*, COALESCE(l.state, -1) AS state, COALESCE(l.rating, 0) AS rating, "
                    "COALESCE(l.progress, 0) AS progress, l.startDate AS startDate "
                    "FROM books b LEFT JOIN library l ON l.id = b.id "
                    "WHERE (l.id IS NULL OR l.state = 0) "
                    "AND ',' || lower(b.tags) || ',' LIKE ? "
                    "ORDER BY b.avgRating DESC LIMIT ?",
                    (f"%,{tag},%", per_tag_limit))
                candidates.update((book["id"], book) for book in rows)

        if not candidates:
            rows = self.db.query(
                "WITH candidates AS ("
                "SELECT * FROM books ORDER BY avgRating DESC LIMIT ?"
                ") "
                "SELECT b.*, COALESCE(l.state, -1) AS state, COALESCE(l.rating, 0) AS rating, "
                "COALESCE(l.progress, 0) AS progress, l.startDate AS startDate "
                "FROM candidates b LEFT JOIN library l ON l.id = b.id "
                "WHERE l.id IS NULL OR l.state = 0",
                (RECOMMENDATION_CANDIDATE_LIMIT,))
            candidates.update((book["id"], book) for book in rows)

        scored = []
        for book in candidates.values():
            tags = {t.strip().lower() for t in (book["tags"] or "").split(",") if t.strip()}
            if g and g not in tags:
                continue
            genres = sorted(tags)
            overlap = len(tags & wanted)
            fav_match = any(g in fav_genres for g in genres)
            score = overlap * 2 + (2 if fav_match else 0)
            
            match_pct = max(58, min(97, 52 + score * 6))
            why = (f"Shares #{next(iter(tags & wanted))} with books you rated highly"
                   if (tags & wanted) else
                   f"Matches your favorite genre: {genres[0].title()}"
                   if fav_match and genres else
                   "Popular pick for readers in this genre")
            
            b_dict = dict(book)
            b_dict["match"] = match_pct
            b_dict["why"] = why
            b_dict["score"] = score
            scored.append(b_dict)

        scored.sort(key=lambda book: (-book["score"], -(book["avgRating"] or 0), book["id"]))
        return scored[offset:offset + limit]


class ChatBasedStrategy(RecommendationStrategy):
    """FR-24: ask the local Ollama model, only on an explicit request (FR-29)."""

    def __init__(self, llm):
        self.llm = llm            # callable(prompt) -> text, wraps Ollama

    def recommend(self, context):
        reply = self.llm(context["prompt"])
        return [{"suggestion": reply}]


class RecommendationEngine:
    def __init__(self, strategy):
        self._strategy = strategy

    def set_strategy(self, strategy):
        self._strategy = strategy         # runtime switch (FR-21)

    def get_recommendations(self, context):
        return self._strategy.recommend(context)
