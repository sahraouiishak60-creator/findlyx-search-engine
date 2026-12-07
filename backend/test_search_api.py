
import unittest
from unittest.mock import patch

import main


class FakeCursor:
    def __init__(self, one=None, many=None):
        self.one = one
        self.many = many or []

    def fetchone(self):
        return self.one

    def fetchall(self):
        return self.many


class FakeConnection:
    def __init__(self, cursors):
        self.cursors = list(cursors)
        self.queries = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=None):
        self.queries.append((query, params))
        if not self.cursors:
            raise AssertionError("Unexpected database query")
        return self.cursors.pop(0)


class SearchApiTests(unittest.TestCase):

    def test_arabic_query_returns_results(self):
        rows = [{
            "id": 1,
            "title": "محرك البحث",
            "url": "https://example.com",
            "description": "محتوى عربي"
        }]

        fake = FakeConnection([
            FakeCursor(one={"total": 1}),
            FakeCursor(many=rows)
        ])

        with patch("main.get_connection", return_value=fake):
            response = main.search(
                main.SearchRequest(query="إِختبار")
            )

        self.assertEqual(response["total"], 1)
        self.assertEqual(len(response["results"]), 1)
        self.assertEqual(response["results"][0]["title"], "محرك البحث")
        self.assertEqual(response["query"], "إِختبار")

    def test_english_query_returns_results(self):
        rows = [{
            "id": 2,
            "title": "Search Engine",
            "url": "https://example.com/search",
            "description": "English content"
        }]

        fake = FakeConnection([
            FakeCursor(one={"total": 1}),
            FakeCursor(many=rows)
        ])

        with patch("main.get_connection", return_value=fake):
            response = main.search(
                main.SearchRequest(query="search")
            )

        self.assertEqual(response["total"], 1)
        self.assertEqual(response["results"][0]["title"], "Search Engine")

    def test_no_results_returns_empty_list(self):
        fake = FakeConnection([
            FakeCursor(one={"total": 0}),
            FakeCursor(many=[])
        ])

        with patch("main.get_connection", return_value=fake):
            response = main.search(
                main.SearchRequest(query="nothing-found")
            )

        self.assertEqual(response["total"], 0)
        self.assertEqual(response["results"], [])

    def test_whitespace_query_does_not_access_database(self):
        with patch("main.get_connection") as connection:
            response = main.search(
                main.SearchRequest(query="   ")
            )

        connection.assert_not_called()
        self.assertEqual(response["total"], 0)
        self.assertEqual(response["results"], [])

    def test_database_failure_returns_503(self):
        with patch(
            "main.get_connection",
            side_effect=RuntimeError("Database unavailable")
        ):
            with self.assertRaises(main.HTTPException) as error:
                main.search(
                    main.SearchRequest(query="test")
                )

        self.assertEqual(error.exception.status_code, 503)

    def test_search_uses_expected_parameter_counts(self):
        fake = FakeConnection([
            FakeCursor(one={"total": 0}),
            FakeCursor(many=[])
        ])

        with patch("main.get_connection", return_value=fake):
            main.search(main.SearchRequest(query="test"))

        self.assertEqual(len(fake.queries), 2)
        self.assertEqual(len(fake.queries[0][1]), 4)
        self.assertEqual(len(fake.queries[1][1]), 11)

    def test_limit_and_offset_are_returned(self):
        fake = FakeConnection([
            FakeCursor(one={"total": 0}),
            FakeCursor(many=[])
        ])

        with patch("main.get_connection", return_value=fake):
            response = main.search(
                main.SearchRequest(
                    query="test",
                    limit=10,
                    offset=20
                )
            )

        self.assertEqual(response["limit"], 10)
        self.assertEqual(response["offset"], 20)


if __name__ == "__main__":
    unittest.main()
