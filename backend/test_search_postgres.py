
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
                    (%s, %s, %s),
                    (%s, %s, %s),
                    (%s, %s, %s),
                    (%s, %s, %s),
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
                    "This document discusses unrelated topics.",

                    "آفاق التقنية الحديثة",
                    "https://test.example/alef",
                    "مستند لاختبار اختلاف الألف.",

                    "العربية لغة جميلة",
                    "https://test.example/diacritics",
                    "مستند لاختبار الحركات والتشكيل.",

                    "يك دليل فارسي",
                    "https://test.example/persian",
                    "مستند لاختبار الياء والكاف الفارسيتين.",

                    "مصطفى في المدرسة",
                    "https://test.example/alif-maqsura",
                    "اختبار الألف المقصورة والياء.",

                    "مسؤول عن المشروع",
                    "https://test.example/waw-hamza",
                    "اختبار الواو والهمزة.",

                    "بيئة البحث الرقمية",
                    "https://test.example/ya-hamza",
                    "اختبار الياء والهمزة.",

                    "محرك   بحث   تجريبي",
                    "https://test.example/whitespace",
                    "اختبار المسافات المتعددة."
                )
            )

            conn.commit()

    def search_titles(self, query):
        response = main.search(
            main.SearchRequest(query=query)
        )

        return [
            item["title"]
            for item in response["results"]
        ]

    def test_arabic_search_executes_on_postgresql(self):
        titles = self.search_titles("إِختبار")

        self.assertTrue(
            any("اختبار" in title for title in titles)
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

    def test_alef_variants(self):
        titles = self.search_titles("افاق")

        self.assertIn("آفاق التقنية الحديثة", titles)

    def test_arabic_diacritics_and_alef_wasla(self):
        titles = self.search_titles("ٱلْعَرَبِيَّة")

        self.assertIn("العربية لغة جميلة", titles)

    def test_persian_yeh_and_kaf(self):
        titles = self.search_titles("یك")

        self.assertIn("يك دليل فارسي", titles)

    def test_alif_maqsura_matches_yeh(self):
        titles = self.search_titles("مصطفي")

        self.assertIn("مصطفى في المدرسة", titles)

    def test_waw_hamza_matches_waw(self):
        titles = self.search_titles("مسوول")

        self.assertIn("مسؤول عن المشروع", titles)

    def test_yeh_hamza_matches_yeh(self):
        titles = self.search_titles("بيية")

        self.assertIn("بيئة البحث الرقمية", titles)

    def test_repeated_whitespace_is_normalized(self):
        titles = self.search_titles("محرك     بحث")

        self.assertIn("محرك   بحث   تجريبي", titles)

    def test_taa_marbuta_is_not_merged_with_haa(self):
        titles = self.search_titles("مدرسه")

        self.assertNotIn("مصطفى في المدرسة", titles)
        self.assertEqual(
            main.normalize_query("مدرسه"),
            "مدرسه"
        )

    def test_python_normalization_variants(self):
        self.assertEqual(
            main.normalize_query("أ إ آ ٱ"),
            "ا ا ا ا"
        )

        self.assertEqual(
            main.normalize_query("ى ي ئ"),
            "ي ي ي"
        )

        self.assertEqual(
            main.normalize_query("ؤ و"),
            "و و"
        )

        self.assertEqual(
            main.normalize_query("ی ک"),
            "ي ك"
        )

        self.assertEqual(
            main.normalize_query("  محرك    بحث  "),
            "محرك بحث"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
