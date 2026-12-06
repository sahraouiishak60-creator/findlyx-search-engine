import unittest
from unittest.mock import patch

import crawler


class AllowRobots:
    def can_fetch(self, user_agent, url):
        return True


class SitemapTests(unittest.TestCase):

    def setUp(self):
        self.origin = "https://example.com:443"

    def test_reads_urlset(self):
        xml = b"""<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <url><loc>https://example.com/page1</loc></url>
            <url><loc>https://example.com/page2</loc></url>
        </urlset>"""

        kind, locations = crawler._read_sitemap_locations(xml)

        self.assertEqual(kind, "urlset")
        self.assertEqual(len(locations), 2)

    def test_reads_sitemap_index_and_child(self):
        index = b"""<sitemapindex>
            <sitemap>
                <loc>https://example.com/child.xml</loc>
            </sitemap>
        </sitemapindex>"""

        child = b"""<urlset>
            <url>
                <loc>https://example.com/page1</loc>
            </url>
        </urlset>"""

        with patch.object(
            crawler,
            "fetch_sitemap",
            side_effect=[
                (index, 200, "https://example.com/index.xml"),
                (child, 200, "https://example.com/child.xml")
            ]
        ):
            with patch.object(
                crawler,
                "_resolve_public_addresses",
                return_value=[(2, "93.184.216.34")]
            ):
                with patch.object(crawler.time, "sleep"):
                    with patch.object(
                        crawler.time,
                        "monotonic",
                        return_value=100.0
                    ):
                        urls = crawler.discover_sitemap_urls(
                            self.origin,
                            ["https://example.com/index.xml"],
                            AllowRobots(),
                            0,
                            {self.origin: 100.0}
                        )

        self.assertIn("https://example.com/page1", urls)

    def test_rejects_external_urls(self):
        xml = b"""<urlset>
            <url>
                <loc>https://evil.example/page</loc>
            </url>
            <url>
                <loc>https://example.com/good</loc>
            </url>
        </urlset>"""

        with patch.object(
            crawler,
            "fetch_sitemap",
            return_value=(
                xml,
                200,
                "https://example.com/sitemap.xml"
            )
        ):
            with patch.object(
                crawler,
                "_resolve_public_addresses",
                return_value=[(2, "93.184.216.34")]
            ):
                with patch.object(crawler.time, "sleep"):
                    with patch.object(
                        crawler.time,
                        "monotonic",
                        return_value=100.0
                    ):
                        urls = crawler.discover_sitemap_urls(
                            self.origin,
                            ["https://example.com/sitemap.xml"],
                            AllowRobots(),
                            0,
                            {self.origin: 100.0}
                        )

        self.assertIn("https://example.com/good", urls)
        self.assertNotIn("https://evil.example/page", urls)


if __name__ == "__main__":
    unittest.main()
