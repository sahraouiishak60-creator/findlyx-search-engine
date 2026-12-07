
import os
import logging
import secrets
import threading
import re
from contextlib import asynccontextmanager
from typing import Optional

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from crawler import crawl

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("findlyx")

DATABASE_URL = os.getenv("DATABASE_URL")
CRAWLER_API_KEY = os.getenv("CRAWLER_API_KEY")

crawl_lock = threading.Lock()


def get_connection():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured")

    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=10
    )


def normalize_query(value: str) -> str:
    """
    Normalize Arabic and Persian search text consistently.
    """
    value = value.lower()

    # Remove Arabic diacritics and tatweel.
    value = re.sub(
        r"[\u064B-\u065F\u0670\u0640]",
        "",
        value
    )

    # Normalize common Arabic and Persian letter variants.
    value = value.translate(str.maketrans({
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ى": "ي",
        "ؤ": "و",
        "ئ": "ي",
        "ی": "ي",
        "ک": "ك"
    }))

    # Collapse repeated whitespace and trim both ends.
    value = re.sub(r"\s+", " ", value).strip()

    return value


def normalized_sql(column: str) -> str:
    """
    Apply the same Arabic and Persian normalization to database text.
    """
    return f"""
        btrim(
            regexp_replace(
                translate(
                    regexp_replace(
                        lower(COALESCE({column}, '')),
                        '[\u064B-\u065F\u0670\u0640]',
                        '',
                        'g'
                    ),
                    'أإآٱىؤئیک',
                    'اااايوييك'
                ),
                '[[:space:]]+',
                ' ',
                'g'
            )
        )
    """


def initialize_database():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS web_documents (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                domain TEXT NOT NULL DEFAULT '',
                crawled_at TIMESTAMPTZ,
                http_status INTEGER,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                search_vector TSVECTOR GENERATED ALWAYS AS (
                    to_tsvector(
                        'english',
                        coalesce(title, '') || ' ' || coalesce(content, '')
                    )
                ) STORED
            )
        """)

        # Safely add crawler columns to older databases.
        conn.execute("""
            ALTER TABLE web_documents
            ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT ''
        """)

        conn.execute("""
            ALTER TABLE web_documents
            ADD COLUMN IF NOT EXISTS domain TEXT NOT NULL DEFAULT ''
        """)

        conn.execute("""
            ALTER TABLE web_documents
            ADD COLUMN IF NOT EXISTS crawled_at TIMESTAMPTZ
        """)

        conn.execute("""
            ALTER TABLE web_documents
            ADD COLUMN IF NOT EXISTS http_status INTEGER
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS web_documents_search_idx
            ON web_documents USING GIN(search_vector)
        """)

        conn.execute("""
            ALTER TABLE web_documents
            ADD COLUMN IF NOT EXISTS search_vector_multi TSVECTOR
            GENERATED ALWAYS AS (
                to_tsvector(
                    'simple',
                    coalesce(title, '') || ' ' || coalesce(content, '')
                )
            ) STORED
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS web_documents_search_multi_idx
            ON web_documents USING GIN(search_vector_multi)
        """)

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
    version="0.6.1",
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
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0, le=100000)


class CrawlRequest(BaseModel):
    seed_urls: list[str]


@app.get("/")
def home():
    return {
        "name": "FINDLYX Search API",
        "version": "0.6.1",
        "database_configured": bool(DATABASE_URL),
        "crawler_configured": bool(CRAWLER_API_KEY)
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

    except Exception:
        logger.exception("Health check failed")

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

        return {
            "indexed_documents": result["total"]
        }

    except Exception:
        logger.exception("Stats request failed")
        raise HTTPException(
            status_code=503,
            detail="Database unavailable"
        )


@app.post("/search")
def search(request: SearchRequest):
    original_query = request.query.strip()
    query = normalize_query(original_query)

    if not query:
        return {
            "query": original_query,
            "total": 0,
            "limit": request.limit,
            "offset": request.offset,
            "results": []
        }

    pattern = f"%{query}%"

    normalized_title = normalized_sql("title")
    normalized_content = normalized_sql("content")

    where_clause = f"""
        (
            search_vector_multi @@ plainto_tsquery('simple', %s)
            OR search_vector @@ plainto_tsquery('english', %s)
            OR {normalized_title} LIKE %s
            OR {normalized_content} LIKE %s
        )
    """

    try:
        with get_connection() as conn:

            count_result = conn.execute(
                f"""
                    SELECT COUNT(*) AS total
                    FROM web_documents
                    WHERE {where_clause}
                """,
                (
                    query,
                    query,
                    pattern,
                    pattern
                )
            ).fetchone()

            total = count_result["total"]

            results = conn.execute(
                f"""
                    SELECT
                        id,
                        title,
                        url,
                        LEFT(content, 320) AS description
                    FROM web_documents
                    WHERE {where_clause}

                    ORDER BY
                        CASE
                            WHEN {normalized_title} = %s THEN 100
                            WHEN {normalized_title} LIKE %s THEN 30
                            ELSE 0
                        END DESC,

                        (
                            ts_rank_cd(
                                to_tsvector(
                                    'simple',
                                    COALESCE(title, '')
                                ),
                                plainto_tsquery('simple', %s),
                                1
                            ) * 4.0

                            +

                            ts_rank_cd(
                                search_vector_multi,
                                plainto_tsquery('simple', %s),
                                1
                            )

                            +

                            ts_rank_cd(
                                search_vector,
                                plainto_tsquery('english', %s),
                                1
                            ) * 0.8
                        ) DESC,

                        id DESC

                    LIMIT %s
                    OFFSET %s
                """,
                (
                    query,
                    query,
                    pattern,
                    pattern,
                    query,
                    pattern,
                    query,
                    query,
                    query,
                    request.limit,
                    request.offset
                )
            ).fetchall()

        return {
            "query": original_query,
            "total": total,
            "limit": request.limit,
            "offset": request.offset,
            "results": results
        }

    except Exception:
        logger.exception("Search request failed")
        raise HTTPException(
            status_code=503,
            detail="Search service temporarily unavailable"
        )


@app.post("/admin/crawl")
def run_crawler(
    request: CrawlRequest,
    crawler_key: Optional[str] = Header(
        default=None,
        alias="X-Crawler-Key"
    )
):
    if not CRAWLER_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Crawler key is not configured"
        )

    if not crawler_key or not secrets.compare_digest(
        crawler_key,
        CRAWLER_API_KEY
    ):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized"
        )

    if not 1 <= len(request.seed_urls) <= 10:
        raise HTTPException(
            status_code=400,
            detail="Provide between 1 and 10 seed URLs"
        )

    if not crawl_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="A crawl is already running"
        )

    try:
        documents = crawl(request.seed_urls)

        saved = 0

        with get_connection() as conn:
            for document in documents:
                conn.execute("""
                    INSERT INTO web_documents (
                        title,
                        url,
                        description,
                        content,
                        domain,
                        crawled_at,
                        http_status
                    )
                    VALUES (%s, %s, %s, %s, %s, NOW(), %s)

                    ON CONFLICT (url)
                    DO UPDATE SET
                        title = EXCLUDED.title,
                        description = EXCLUDED.description,
                        content = EXCLUDED.content,
                        domain = EXCLUDED.domain,
                        crawled_at = NOW(),
                        http_status = EXCLUDED.http_status
                """, (
                    document["title"],
                    document["url"],
                    document.get("description", ""),
                    document["content"],
                    document.get("domain", ""),
                    document.get("http_status", 200)
                ))

                saved += 1

            conn.commit()

        logger.info(
            "Crawler finished: %s documents saved or updated",
            saved
        )

        return {
            "status": "completed",
            "discovered": len(documents),
            "saved_or_updated": saved
        }

    except Exception:
        logger.exception("Crawler failed")
        raise HTTPException(
            status_code=500,
            detail="Crawler operation failed"
        )

    finally:
        crawl_lock.release()
