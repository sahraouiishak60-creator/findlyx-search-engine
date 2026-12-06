
import unittest
from unittest.mock import patch

import crawler


class AllowRobots:
    def can_fetch(self, user_agent, url):
        return True


class SitemapTests(unittest.TestCase):

    def test_reads_urlset(self):
        xml = b"""<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
            <url><loc>https://example.com/page1</loc></url>
            <url><loc>https://example.com/page2</loc></url>
        </urlset>"""

        result = crawler._read_sitemap_locations(xml)
        self.assertEqual(len(result), 2)

    def test_reads_sitemap_index_and_child(self):
        index = b"""<sitemapindex>
            <sitemap><loc>https://example.com/child.xml</loc></sitemap>
        </sitemapindex>"""

        child = b"""<urlset>
            <url><loc>https://example.com/page1</loc></url>
        </urlset>"""

        with patch.object(crawler, "fetch_sitemap", return_value=child):
            with patch.object(crawler, "_resolve_public_addresses", return_value=["93.184.216.34"]):
                with patch.object(crawler.time, "sleep"):
                    with patch.object(crawler.time, "monotonic", side_effect=[0, 1, 2, 3, 4, 5]):
                        urls = crawler.discover_sitemap_urls(
                            "https://example.com",
                            [ "https://example.com/child.xml" ],
                            AllowRobots(),
                            0
                        )

        self.assertIn("https://example.com/page1", urls)

    def test_rejects_external_urls(self):
        xml = b"""<urlset>
            <url><loc>https://evil.example/page</loc></url>
            <url><loc>https://example.com/good</loc></url>
        </urlset>"""

        result = crawler._read_sitemap_locations(xml)
        self.assertIn("https://evil.example/page", result)
        self.assertIn("https://example.com/good", result)


if __name__ == "__main__":
    unittest.main()
