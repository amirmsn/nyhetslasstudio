import sqlite3
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).parent / "vocab.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vocabulary (
                lemma TEXT PRIMARY KEY,
                surface_form TEXT,
                pos TEXT,
                meaning TEXT DEFAULT '',
                status TEXT DEFAULT 'learning',
                context_sentence TEXT,
                source_url TEXT,
                updated_at TEXT
            )
        """)
        # Safe migration if upgrading from existing vocab.db
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(vocabulary)").fetchall()]
        if "meaning" not in cols:
            conn.execute("ALTER TABLE vocabulary ADD COLUMN meaning TEXT DEFAULT ''")


def get_learning_words() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT lemma, surface_form, pos, meaning, status, context_sentence, source_url, updated_at
            FROM vocabulary
            WHERE status = 'learning'
            ORDER BY updated_at DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def get_stats() -> dict:
    with get_connection() as conn:
        known = conn.execute(
            "SELECT COUNT(*) FROM vocabulary WHERE status = 'known'"
        ).fetchone()[0]
        learning = conn.execute(
            "SELECT COUNT(*) FROM vocabulary WHERE status = 'learning'"
        ).fetchone()[0]
        return {"known": known, "learning": learning}


def upsert_word(
    lemma: str,
    pos: str,
    status: str,
    surface_form: str = "",
    meaning: str = "",
    sentence: str = "",
    url: str = "",
):
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO vocabulary (lemma, surface_form, pos, meaning, status, context_sentence, source_url, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(lemma) DO UPDATE SET
                status = excluded.status,
                surface_form = COALESCE(NULLIF(excluded.surface_form, ''), vocabulary.surface_form),
                meaning = COALESCE(NULLIF(excluded.meaning, ''), vocabulary.meaning),
                context_sentence = COALESCE(NULLIF(excluded.context_sentence, ''), vocabulary.context_sentence),
                source_url = COALESCE(NULLIF(excluded.source_url, ''), vocabulary.source_url),
                updated_at = excluded.updated_at
            """,
            (
                lemma.lower().strip(),
                surface_form.strip(),
                pos,
                meaning.strip(),
                status,
                sentence.strip(),
                url,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )


def delete_word(lemma: str):
    with get_connection() as conn:
        conn.execute("DELETE FROM vocabulary WHERE lemma = ?", (lemma.lower().strip(),))