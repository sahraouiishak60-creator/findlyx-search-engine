
import os
import logging

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("findlyx")

DATABASE_URL = os.getenv("DATABASE_URL")

app = FastAPI(
    title="FINDLYX Search API",
    description="The community search engine API",
    version="0.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)


def get_connection():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured")

    return psycopg.connect(
        DATABASE_URL,
        connect_timeout=10,
        row_factory=dict_row
    )


def initialize_database():
    seed_documents = [
        (
            "Welcome to FINDLYX",
            "https://github.com/sahraouiishak60-creator/findlyx-search-engine",
            "The community project building FINDLYX.",
            "FINDLYX is a community web search project."
        ),
        (
            "Python Programming",
            "https://www.python.org/",
            "Official Python programming language website.",
            "Python is a programming language."
        ),
        (
            "Open Source Software",
            "https://opensource.org/",
            "Information about open source software.",
            "Open source software and licenses."
        ),
    ]

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS web_documents (
                    id BIGSERIAL PRIMARY KEY,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    search_vector TSVECTOR GENERATED ALWAYS AS (
                        to_tsvector(
                            'simple',
                            coalesce(title, '') || ' ' ||
                            coalesce(description, '') || ' ' ||
                            coalesce(content, '')
                        )
                    ) STORED
                )
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS web_documents_search_idx
                ON web_documents USING GIN (search_vector)
            """)

            cursor.executemany("""
                INSERT INTO web_documents
                    (title, url, description, content)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (url) DO NOTHING
            """, seed_documents)

        connection.commit()


@app.on_event("startup")
def startup():
    try:
        initialize_database()
        logger.info("FINDLYX database initialized successfully")
    except Exception:
        logger.exception("FINDLYX database initialization failed")


@app.get("/")
def home():
    return {
        "project": "FINDLYX",
        "status": "running",
        "version": "0.2.0",
        "database_configured": bool(DATABASE_URL)
    }


@app.get("/health")
def health():
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()

        return {
            "status": "healthy",
            "database": "connected"
        }

    except Exception as error:
        logger.warning("Database health check failed: %s", error)

        return {
            "status": "degraded",
            "database": "disconnected"
        }


@app.get("/stats")
def stats():
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) AS total FROM web_documents"
                )
                row = cursor.fetchone()

        return {
            "indexed_documents": row["total"]
        }

    except Exception as error:
        logger.exception("Could not read index statistics")

        raise HTTPException(
            status_code=503,
            detail="Search database is unavailable"
        ) from error


@app.post("/search")
def search(request: SearchRequest):
    query = request.query.strip()

    if not query:
        return {
            "query": query,
            "total": 0,
            "results": []
        }

    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT
                        title,
                        url,
                        description,
                        ts_rank_cd(
                            search_vector,
                            plainto_tsquery('simple', %s)
                        ) AS score
                    FROM web_documents
                    WHERE
                        search_vector @@ plainto_tsquery('simple', %s)
                        OR title ILIKE %s
                        OR description ILIKE %s
                        OR content ILIKE %s
                    ORDER BY score DESC, title ASC
                    LIMIT 20
                """, (
                    query,
                    query,
                    f"%{query}%",
                    f"%{query}%",
                    f"%{query}%"
                ))

                results = cursor.fetchall()

        return {
            "query": query,
            "total": len(results),
            "results": [
                {
                    "title": row["title"],
                    "url": row["url"],
                    "description": row["description"]
                }
                for row in results
            ]
        }

    except Exception as error:
        logger.exception("Search request failed")

        raise HTTPException(
            status_code=503,
            detail="Search database is unavailable"
        ) from error
