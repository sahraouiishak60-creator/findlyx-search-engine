
import os
import unittest

from psycopg.conninfo import conninfo_to_dict

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is required for PostgreSQL integration tests"
    )

connection_info = conninfo_to_dict(DATABASE_URL)

if (
    connection_info.get("dbname") != "findlyx_test"
    or connection_info.get("host") not in ("localhost", "127.0.0.1")
):
    raise RuntimeError(
        "Safety check failed: tests must use the isolated local findlyx_test database"
    )

import main


class PostgreSQLSearchIntegrationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        main.initialize_database()

    def setUp(self):
        with main.get_connection() as conn:
            conn.execute(
                "TRUNCATE TABLE web_documents RESTART IDENTITY"
            )

            conn.execute(
                """
                INSERT INTO web_documents
                    (title, url, content)
                VALUES
                    (%s, %s, %s),
                    (%s, %s, %s),
                    (%s, %s, %s),
                    (%s, %s, %s)
                """,
                (
                    "اختبار محرك البحث العربي",
                    "https://test.example/arabic",
                    "هذا مستند عربي لاختبار البحث والفهرسة.",

                    "Search Engine Testing Guide",
                    "https://test.example/english-one",
                    "A guide to testing a search engine.",

                    "Advanced Search Engine Design",
                    "https://test.example/english-two",
                    "Advanced search engine architecture.",

                    "Unrelated Document",
                    "https://test.example/other",
                    "This document discusses unrelated topics."
                )
            )

            conn.commit()

    def test_arabic_search_executes_on_postgresql(self):
        response = main.search(
            main.SearchRequest(query="إِختبار")
        )

        self.assertGreaterEqual(response["total"], 1)
        self.assertTrue(
            any(
                "اختبار" in item["title"]
                for item in response["results"]
            )
        )

    def test_english_full_text_search(self):
        response = main.search(
            main.SearchRequest(query="search engine")
        )

        self.assertGreaterEqual(response["total"], 2)

    def test_search_pagination_on_postgresql(self):
        response = main.search(
            main.SearchRequest(
                query="search",
                limit=1,
                offset=1
            )
        )

        self.assertEqual(response["total"], 2)
        self.assertEqual(response["limit"], 1)
        self.assertEqual(response["offset"], 1)
        self.assertEqual(len(response["results"]), 1)

    def test_unmatched_query_returns_empty_results(self):
        response = main.search(
            main.SearchRequest(query="zzunmatchedquery")
        )

        self.assertEqual(response["total"], 0)
        self.assertEqual(response["results"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
