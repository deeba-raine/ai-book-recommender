"""recommendation_engine.py: Behavioral pattern, Strategy (Design Pattern 3).

RecommendationEngine is the context. Each algorithm is its own class that
implements recommend(context), so strategies swap at runtime (FR-21, NFR-09).
"""
from abc import ABC, abstractmethod

from database_manager import normalize_tags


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
        genre = next(iter(normalize_tags(context.get("genre", ""))), "")
        if terms and genre:
            return self.db.query(
                "SELECT b.* FROM books_fts JOIN books b ON b.id = books_fts.rowid "
                "JOIN book_tags bt ON bt.book_id = b.id "
                "WHERE books_fts MATCH ? AND bt.tag = ? ORDER BY rank LIMIT 50",
                (terms, genre))
        if terms:
            return self.db.query(
                "SELECT b.* FROM books_fts JOIN books b ON b.id = books_fts.rowid "
                "WHERE books_fts MATCH ? ORDER BY rank LIMIT 50", (terms,))
        if genre:
            return self.db.query(
                "SELECT b.* FROM book_tags bt JOIN books b ON b.id = bt.book_id "
                "WHERE bt.tag = ? LIMIT 50", (genre,))
        return self.db.query("SELECT * FROM books LIMIT 50")


class DashboardStrategy(RecommendationStrategy):
    """FR-23: rank unread books by overlap with rated books and favorite genres."""

    CANDIDATE_LIMIT = 1000
    MAX_CANDIDATES = 5000

    def __init__(self, db, cancel_event=None):
        self.db = db
        self.cancel_event = cancel_event

    def recommend(self, context):
        liked = self.db.query(
            "SELECT bt.tag, COUNT(*) AS count FROM library l "
            "JOIN book_tags bt ON bt.book_id = l.id "
            "WHERE l.rating >= 4 GROUP BY bt.tag",
            cancel_event=self.cancel_event)
        tag_counts = {row["tag"]: row["count"] for row in liked}
        wanted = set(tag_counts)

        # Favorite genres from settings
        fav_rows = self.db.query(
            "SELECT value FROM settings WHERE key = 'fav_genres'",
            cancel_event=self.cancel_event)
        fav_genres = normalize_tags(fav_rows[0]["value"]) if fav_rows and fav_rows[0]["value"] else set()

        limit, offset = context.get("limit", 4), context.get("offset", 0)
        genre = next(iter(normalize_tags(context.get("genre", ""))), "")
        preferences = {genre} if genre else fav_genres | wanted

        if preferences:
            ordered_preferences = sorted(preferences)
            preference_marks = ",".join("?" for _ in ordered_preferences)
            wanted_tags = sorted(wanted)
            favorite_tags = sorted(fav_genres)
            scoring_tags = sorted(wanted | fav_genres)
            # Keep the first page bounded and expand the pool for deeper pages.
            candidate_limit = min(
                self.MAX_CANDIDATES,
                max(self.CANDIDATE_LIMIT, offset + limit * 50),
            )
            overlap_expr = (
                "SUM(CASE WHEN bt.tag IN (" + ",".join("?" for _ in wanted_tags) +
                ") THEN 1 ELSE 0 END)" if wanted_tags else "0"
            )
            favorite_expr = (
                "MAX(CASE WHEN bt.tag IN (" + ",".join("?" for _ in favorite_tags) +
                ") THEN 1 ELSE 0 END)" if favorite_tags else "0"
            )
            matched_expr = (
                "GROUP_CONCAT(CASE WHEN bt.tag IN (" + ",".join("?" for _ in wanted_tags) +
                ") THEN bt.tag END, ',')" if wanted_tags else "''"
            )
            preference_match_expr = (
                "SUM(CASE WHEN bt.tag IN (" + ",".join("?" for _ in scoring_tags) +
                ") THEN 1 ELSE 0 END)" if scoring_tags else "0"
            )
            rows = self.db.query(
                "WITH candidate_ids AS ("
                "SELECT DISTINCT candidate_bt.book_id "
                "FROM book_tags candidate_bt "
                "LEFT JOIN library candidate_l ON candidate_l.id = candidate_bt.book_id "
                "WHERE candidate_bt.tag IN (" + preference_marks + ") "
                "AND (candidate_l.id IS NULL OR candidate_l.state = 0) "
                "LIMIT ?"
                "), tag_matches AS ("
                "SELECT bt.book_id, " + overlap_expr + " AS overlap, "
                + favorite_expr + " AS fav_match, " + matched_expr + " AS matched_tags, "
                + preference_match_expr + " AS matched_preferences, COUNT(*) AS total_tags "
                "FROM book_tags bt JOIN candidate_ids c ON c.book_id = bt.book_id "
                "GROUP BY bt.book_id"
                "), scored AS ("
                "SELECT book_id, overlap, fav_match, matched_tags, matched_preferences, "
                "total_tags, CASE WHEN total_tags > 0 "
                "THEN 100.0 * matched_preferences / total_tags ELSE 0 END AS score "
                "FROM tag_matches"
                ") "
                "SELECT b.*, COALESCE(l.state, -1) AS state, "
                "COALESCE(l.rating, 0) AS rating, COALESCE(l.progress, 0) AS progress, "
                "l.startDate AS startDate, scored.overlap, scored.fav_match, "
                "scored.matched_tags, scored.matched_preferences, scored.total_tags, "
                "scored.score "
                "FROM scored JOIN books b ON b.id = scored.book_id "
                "LEFT JOIN library l ON l.id = b.id "
                "WHERE l.id IS NULL OR l.state = 0 "
                "ORDER BY scored.score DESC, b.avgRating DESC, b.id "
                "LIMIT ? OFFSET ?",
                tuple(ordered_preferences + [candidate_limit]
                      + wanted_tags + favorite_tags + wanted_tags + scoring_tags)
                + (limit, offset),
                cancel_event=self.cancel_event,
            )
        else:
            rows = self.db.query(
                "SELECT b.*, COALESCE(l.state, -1) AS state, "
                "COALESCE(l.rating, 0) AS rating, COALESCE(l.progress, 0) AS progress, "
                "l.startDate AS startDate, 0 AS overlap, 0 AS fav_match, "
                "'' AS matched_tags, 0 AS matched_preferences, 0 AS total_tags, 0 AS score "
                "FROM books b LEFT JOIN library l ON l.id = b.id "
                "WHERE l.id IS NULL OR l.state = 0 "
                "ORDER BY b.avgRating DESC, b.id LIMIT ? OFFSET ?",
                (limit, offset),
                cancel_event=self.cancel_event,
            )

        recommendations = []
        for book in rows:
            matched_tags = set(filter(None, (book["matched_tags"] or "").split(",")))
            book_tags = normalize_tags(book["tags"])
            matched_favorites = sorted(book_tags & fav_genres)
            matched_preferences = book["matched_preferences"]
            total_tags = book["total_tags"]
            match_pct = (
                round(100 * matched_preferences / total_tags)
                if wanted or fav_genres else None
            )
            why = (
                f"Shares #{sorted(matched_tags)[0]} with books you rated highly "
                f"({matched_preferences} of {total_tags} tags match)"
                if matched_tags else
                f"Matches {matched_preferences} of {total_tags} tags from your favorite genres"
                if matched_favorites else
                "No tag overlap with your favorites or highly rated books"
                if wanted or fav_genres else
                "Popular pick for readers in this genre"
            )
            b_dict = dict(book)
            b_dict["match"] = match_pct
            b_dict["why"] = why
            recommendations.append(b_dict)
        return recommendations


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
