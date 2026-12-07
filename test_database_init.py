
import unittest
from unittest.mock import patch

import main


class FakeConnection:
    def __init__(self):
        self.executed_queries = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query):
        self.executed_queries.append(query)

    def commit(self):
        self.committed = True


class DatabaseInitializationTests(unittest.TestCase):

    def setUp(self):
        self.fake_connection = FakeConnection()

    @patch("main.get_connection")
    def test_initialization_uses_mock_connection(self, mock_connection):
        mock_connection.return_value = self.fake_connection

        main.initialize_database()

        mock_connection.assert_called_once()

        self.assertTrue(
            self.fake_connection.committed,
            "Database initialization should commit changes"
        )

    @patch("main.get_connection")
    def test_creates_web_documents_table(self, mock_connection):
        mock_connection.return_value = self.fake_connection

        main.initialize_database()

        queries = "\n".join(
            self.fake_connection.executed_queries
        )

        self.assertIn(
            "CREATE TABLE IF NOT EXISTS web_documents",
            queries
        )

    @patch("main.get_connection")
    def test_adds_all_required_columns_safely(self, mock_connection):
        mock_connection.return_value = self.fake_connection

        main.initialize_database()

        queries = "\n".join(
            self.fake_connection.executed_queries
        )

        required_migrations = [
            "ADD COLUMN IF NOT EXISTS description",
            "ADD COLUMN IF NOT EXISTS domain",
            "ADD COLUMN IF NOT EXISTS crawled_at",
            "ADD COLUMN IF NOT EXISTS http_status"
        ]

        for migration in required_migrations:
            with self.subTest(migration=migration):
                self.assertIn(migration, queries)

    @patch("main.get_connection")
    def test_creates_search_indexes(self, mock_connection):
        mock_connection.return_value = self.fake_connection

        main.initialize_database()

        queries = "\n".join(
            self.fake_connection.executed_queries
        )

        self.assertIn(
            "web_documents_search_idx",
            queries
        )

        self.assertIn(
            "web_documents_search_multi_idx",
            queries
        )

    @patch("main.get_connection")
    def test_does_not_drop_existing_table(self, mock_connection):
        mock_connection.return_value = self.fake_connection

        main.initialize_database()

        queries = "\n".join(
            self.fake_connection.executed_queries
        ).upper()

        self.assertNotIn(
            "DROP TABLE",
            queries
        )

        self.assertNotIn(
            "TRUNCATE TABLE",
            queries
        )


if __name__ == "__main__":
    unittest.main()
