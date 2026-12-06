import unittest
from unittest.mock import patch

import crawler


class AllowRobots:
    def can_fetch(self, user_agent, url):
        return True


class DenyRobots:
    def can_fetch(self, user_agent, url):
        return False


class SitemapTests(unittest.TestCase):

    def setUp(self):
        self.origin = "https://example.com:443"

    def discover(self, declared, robots=None):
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
                    return crawler.discover_sitemap_urls(
                        self.origin,
                        declared,
                        robots or AllowRobots(),
                        0,
                        {self.origin: 100.0}
                    )

    def test_reads_urlset(self):
        xml = b"""<urlset>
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
            <url><loc>https://example.com/page1</loc></url>
        </urlset>"""

        with patch.object(
            crawler,
            "fetch_sitemap",
            side_effect=[
                (index, 200, "https://example.com/index.xml"),
                (child, 200, "https://example.com/child.xml")
            ]
        ):
            urls = self.discover(
                ["https://example.com/index.xml"]
            )

        self.assertIn("https://example.com/page1", urls)

    def test_rejects_external_urls(self):
        xml = b"""<urlset>
            <url><loc>https://evil.example/page</loc></url>
            <url><loc>https://example.com/good</loc></url>
        </urlset>"""

        with patch.object(
            crawler,
            "fetch_sitemap",
            return_value=(
                xml, 200, "https://example.com/sitemap.xml"
            )
        ):
            urls = self.discover(
                ["https://example.com/sitemap.xml"]
            )

        self.assertIn("https://example.com/good", urls)
        self.assertNotIn("https://evil.example/page", urls)

    def test_rejects_malformed_xml(self):
        kind, locations = crawler._read_sitemap_locations(
            b"<urlset><url><loc>broken"
        )

        self.assertIsNone(kind)
        self.assertEqual(locations, [])

    def test_rejects_unknown_xml_root(self):
        kind, locations = crawler._read_sitemap_locations(
            b"<html><body>Not a sitemap</body></html>"
        )

        self.assertIsNone(kind)
        self.assertEqual(locations, [])

    def test_respects_robots_denial(self):
        with patch.object(crawler, "fetch_sitemap") as fetch:
            urls = self.discover(
                ["https://example.com/sitemap.xml"],
                DenyRobots()
            )

        fetch.assert_not_called()
        self.assertEqual(urls, [])

    def test_rejects_external_final_sitemap_url(self):
        xml = b"""<urlset>
            <url><loc>https://example.com/page</loc></url>
        </urlset>"""

        with patch.object(
            crawler,
            "fetch_sitemap",
            return_value=(
                xml, 200, "https://evil.example/sitemap.xml"
            )
        ):
            urls = self.discover(
                ["https://example.com/sitemap.xml"]
            )

        self.assertEqual(urls, [])

    def test_limits_sitemap_files(self):
        index = b"""<sitemapindex>
            <sitemap><loc>https://example.com/a.xml</loc></sitemap>
            <sitemap><loc>https://example.com/b.xml</loc></sitemap>
            <sitemap><loc>https://example.com/c.xml</loc></sitemap>
            <sitemap><loc>https://example.com/d.xml</loc></sitemap>
        </sitemapindex>"""

        child = b"""<urlset>
            <url><loc>https://example.com/page</loc></url>
        </urlset>"""

        with patch.object(
            crawler,
            "fetch_sitemap",
            side_effect=[
                (index, 200, "https://example.com/index.xml"),
                (child, 200, "https://example.com/a.xml"),
                (child, 200, "https://example.com/b.xml")
            ]
        ) as fetch:
            self.discover(
                ["https://example.com/index.xml"]
            )

        self.assertEqual(fetch.call_count, 3)

    def test_limits_discovered_urls(self):
        entries = b"".join(
            (
                "<url><loc>https://example.com/page"
                + str(i)
                + "</loc></url>"
            ).encode()
            for i in range(60)
        )

        xml = b"<urlset>" + entries + b"</urlset>"

        with patch.object(
            crawler,
            "fetch_sitemap",
            return_value=(
                xml, 200, "https://example.com/sitemap.xml"
            )
        ):
            urls = self.discover(
                ["https://example.com/sitemap.xml"]
            )

        self.assertEqual(
            len(urls),
            crawler.MAX_SITEMAP_URLS
        )

    def test_limits_failed_sitemap_attempts(self):
        declared = [
            "https://example.com/sitemap"
            + str(i)
            + ".xml"
            for i in range(10)
        ]

        with patch.object(
            crawler,
            "fetch_sitemap",
            return_value=(
                None,
                404,
                "https://example.com/sitemap.xml"
            )
        ) as fetch:
            urls = self.discover(declared)

        self.assertEqual(
            fetch.call_count,
            crawler.MAX_SITEMAP_FILES
        )
        self.assertEqual(urls, [])

    def test_rejects_xml_doctype(self):
        xml = b"""<!DOCTYPE urlset [
            <!ENTITY harmless "blocked">
        ]>
        <urlset>
            <url><loc>&harmless;</loc></url>
        </urlset>"""

        kind, locations = crawler._read_sitemap_locations(xml)

        self.assertIsNone(kind)
        self.assertEqual(locations, [])

    def test_rejects_xml_entity_expansion(self):
        xml = b"""<!DOCTYPE urlset [
            <!ENTITY a "1234567890">
            <!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">
        ]>
        <urlset>
            <url><loc>&b;</loc></url>
        </urlset>"""

        kind, locations = crawler._read_sitemap_locations(xml)

        self.assertIsNone(kind)
        self.assertEqual(locations, [])


if __name__ == "__main__":
    unittest.main()
    
