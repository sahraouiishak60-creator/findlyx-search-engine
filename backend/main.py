
import os
import logging
from contextlib import asynccontextmanager

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("findlyx")

DATABASE_URL = os.getenv("DATABASE_URL")


def get_connection():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured")

    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=10
    )


def initialize_database():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS web_documents (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                content TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                search_vector TSVECTOR GENERATED ALWAYS AS (
                    to_tsvector(
                        'english',
                        coalesce(title, '') || ' ' || coalesce(content, '')
                    )
                ) STORED
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS web_documents_search_idx
            ON web_documents USING GIN(search_vector)
        """)

        samples = [
            (
                "Welcome to FINDLYX",
                "https://findlyx.example/welcome",
                "FINDLYX is a community-driven search engine project."
            ),
            (
                "The Open Web",
                "https://findlyx.example/open-web",
                "Discover websites and information across the open web."
            ),
            (
                "Search Technology",
                "https://findlyx.example/search",
                "Search engines help people find useful information online."
            )
        ]

        for title, url, content in samples:
            conn.execute("""
                INSERT INTO web_documents (title, url, content)
                VALUES (%s, %s, %s)
                ON CONFLICT (url) DO NOTHING
            """, (title, url, content))

        conn.commit()


@asynccontextmanager
async def lifespan(app):
    try:
        initialize_database()
        logger.info("Database initialized successfully")
    except Exception:
        logger.exception("Database initialization failed")

    yield


app = FastAPI(
    title="FINDLYX Search API",
    description="The community search engine API",
    version="0.2.0",
    telemetry={
        "tracing": False,
        "metrics": False,
        "logs": False
    },
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"]
)


class SearchRequest(BaseModel):
    query: str


@app.get("/")
def home():
    return {
        "name": "FINDLYX Search API",
        "version": "0.2.0",
        "database_configured": bool(DATABASE_URL)
    }


@app.get("/health")
def health():
    try:
        with get_connection() as conn:
            conn.execute("SELECT 1")

        return {
            "status": "healthy",
            "database": "connected"
        }
    except Exception as exc:
        logger.error("Health check failed: %s", exc)

        return {
            "status": "degraded",
            "database": "disconnected"
        }


@app.get("/stats")
def stats():
    try:
        with get_connection() as conn:
            result = conn.execute(
                "SELECT COUNT(*) AS total FROM web_documents"
            ).fetchone()

        return {"indexed_documents": result["total"]}
    except Exception as exc:
        logger.exception("Stats request failed")
        return {"error": "Database unavailable"}


@app.post("/search")
def search(request: SearchRequest):
    query = request.query.strip()

    if not query:
        return {"query": query, "results": []}

    try:
        with get_connection() as conn:
            results = conn.execute("""
                SELECT id, title, url, content AS description
                FROM web_documents
                WHERE search_vector @@ plainto_tsquery('english', %s)
                   OR title ILIKE %s
                   OR content ILIKE %s
                ORDER BY
                    ts_rank(
                        search_vector,
                        plainto_tsquery('english', %s)
                    ) DESC
                LIMIT 20
            """, (
                query,
                f"%{query}%",
                f"%{query}%",
                query
            )).fetchall()

        return {
            "query": query,
            "total": len(results),
            "results": results
        }

    except Exception:
        logger.exception("Search request failed")
        return {
            "query": query,
            "results": [],
            "error": "Search service temporarily unavailable"
        }
