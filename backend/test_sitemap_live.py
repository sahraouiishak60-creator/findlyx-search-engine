
import time
import urllib.parse

import crawler


BASE_URL = "https://realpython.com/"


def main():
    print("FINDLYX live sitemap test")
    print("Target:", BASE_URL)

    parsed, hostname, port = crawler._parse_url(BASE_URL)
    origin = crawler._origin(parsed, hostname, port)

    print("Step 1: Checking robots.txt...")
    robots, delay, declared_sitemaps = crawler.get_robots(BASE_URL)

    if robots is None:
        raise SystemExit(
            "FAILED: robots.txt could not be verified. "
            "Stopped safely."
        )

    print("robots.txt verified.")
    print("Crawl delay:", delay)
    print("Declared sitemaps:", len(declared_sitemaps))

    last_request = {
        origin: time.monotonic()
    }

    print("Step 2: Discovering sitemap URLs...")
    print("Maximum sitemap files:", crawler.MAX_SITEMAP_FILES)
    print("Maximum discovered URLs:", crawler.MAX_SITEMAP_URLS)

    discovered = crawler.discover_sitemap_urls(
        origin=origin,
        declared_sitemaps=declared_sitemaps,
        robots=robots,
        delay=delay,
        last_request=last_request
    )

    print()
    print("Discovered URLs:", len(discovered))

    for index, url in enumerate(discovered, start=1):
        print(f"{index}. {url}")

    if not discovered:
        raise SystemExit(
            "TEST INCONCLUSIVE: no permitted page URLs "
            "were discovered from the sitemap."
        )

    print()
    print("PASS: Live sitemap discovery completed.")
    print("No discovered page was visited.")
    print("No database was accessed or modified.")


if __name__ == "__main__":
    main()
