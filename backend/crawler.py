import ipaddress
import logging
import socket
import time
import urllib.error
import urllib.parse
import urllib.robotparser
import urllib.request
from html.parser import HTMLParser

logger = logging.getLogger("findlyx.crawler")

USER_AGENT = "FINDLYXBot/1.0 (+https://findlyx.onrender.com)"

TIMEOUT = 10
MAX_BYTES = 1_000_000
MAX_PAGES = 10
MAX_LINKS = 30
MAX_SEEDS = 10
DEFAULT_DELAY = 2.0
MAX_DELAY = 30.0


def validate_url(url):
    """Allow only public HTTP/HTTPS URLs on standard web ports."""
    try:
        parsed = urllib.parse.urlsplit(url)

        if parsed.scheme not in ("http", "https"):
            return False

        if not parsed.hostname:
            return False

        if parsed.username or parsed.password:
            return False

        host = parsed.hostname.lower()

        if "%" in host:
            return False

        if host == "localhost" or host.endswith(".localhost"):
            return False

        port = parsed.port
        if port is not None and port not in (80, 443):
            return False

        if parsed.scheme == "http" and port not in (None, 80):
            return False

        if parsed.scheme == "https" and port not in (None, 443):
            return False

        addresses = socket.getaddrinfo(
            host,
            port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM
        )

        if not addresses:
            return False

        for address in addresses:
            ip = ipaddress.ip_address(address[4][0])
            if not ip.is_global:
                return False

        return True

    except (ValueError, OSError, socket.gaierror):
        return False
    except Exception:
        return False


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not validate_url(newurl):
            raise urllib.error.URLError(
                "Redirect to a non-public address blocked"
            )

        return super().redirect_request(
            req, fp, code, msg, headers, newurl
        )


OPENER = urllib.request.build_opener(SafeRedirectHandler)


def fetch(url):
    """Fetch an HTML page with size and URL restrictions."""
    if not validate_url(url):
        raise ValueError("URL is not a permitted public address")

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html"
        }
    )

    with OPENER.open(request, timeout=TIMEOUT) as response:
        content_type = response.headers.get("Content-Type", "").lower()

        if "text/html" not in content_type:
            return None, response.status, response.geturl()

        data = response.read(MAX_BYTES + 1)

        if len(data) > MAX_BYTES:
            raise ValueError("Page exceeds the size limit")

        return data, response.status, response.geturl()


def fetch_robots(robots_url):
    """Fetch robots.txt as plain text, not as HTML."""
    if not validate_url(robots_url):
        raise ValueError("Robots URL is not permitted")

    request = urllib.request.Request(
        robots_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/plain,*/*"
        }
    )

    try:
        with OPENER.open(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_BYTES + 1)

            if len(data) > MAX_BYTES:
                raise ValueError("robots.txt exceeds the size limit")

            return data, response.status, response.geturl()

    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404):
            return None, exc.code, robots_url
        raise


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = []
        self.text = []
        self.links = []
        self.in_title = False
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)

        if tag == "title":
            self.in_title = True

        if tag in ("script", "style", "noscript", "svg"):
            self.skip += 1

        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

        if tag in ("script", "style", "noscript", "svg"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        value = " ".join(data.split())

        if not value:
            return

        if self.in_title:
            self.title.append(value)

        if not self.skip:
            self.text.append(value)


def get_robots(url):
    """Return robots rules and a safe crawl delay."""
    parsed = urllib.parse.urlsplit(url)

    robots_url = urllib.parse.urlunsplit((
        parsed.scheme,
        parsed.netloc,
        "/robots.txt",
        "",
        ""
    ))

    parser = urllib.robotparser.RobotFileParser()
    parser.set_url(robots_url)

    try:
        data, status, final_url = fetch_robots(robots_url)

        if status in (401, 403):
            return None, DEFAULT_DELAY

        if status == 404:
            parser.parse([])
            return parser, DEFAULT_DELAY

        if status != 200 or data is None:
            return None, DEFAULT_DELAY

        original = urllib.parse.urlsplit(robots_url)
        final = urllib.parse.urlsplit(final_url)

        if (
            original.scheme.lower() != final.scheme.lower()
            or original.netloc.lower() != final.netloc.lower()
        ):
            return None, DEFAULT_DELAY

        lines = data.decode(
            "utf-8", errors="replace"
        ).splitlines()

        parser.parse(lines)

        delay = parser.crawl_delay("FINDLYXBot")

        if delay is None:
            delay = parser.crawl_delay("*")

        try:
            delay = float(delay or DEFAULT_DELAY)
        except (TypeError, ValueError):
            delay = DEFAULT_DELAY

        delay = max(DEFAULT_DELAY, min(delay, MAX_DELAY))

        return parser, delay

    except Exception as exc:
        logger.warning(
            "Could not verify robots.txt for %s: %s",
            url,
            exc
        )
        return None, DEFAULT_DELAY


def crawl(seed_urls):
    """Crawl a small number of pages while respecting robots.txt."""
    queue = list(dict.fromkeys(seed_urls))[:MAX_SEEDS]

    visited = set()
    robots_cache = {}
    last_request = {}
    documents = []

    while queue and len(documents) < MAX_PAGES:
        url = queue.pop(0)

        if url in visited:
            continue

        visited.add(url)

        if not validate_url(url):
            continue

        parsed_url = urllib.parse.urlsplit(url)
        origin = (
            parsed_url.scheme.lower()
            + "://"
            + parsed_url.netloc.lower()
        )

        if origin not in robots_cache:
            robots_cache[origin] = get_robots(url)

        robots, delay = robots_cache[origin]

        if robots is None:
            continue

        if not robots.can_fetch("FINDLYXBot", url):
            continue

        wait = delay - (
            time.monotonic() - last_request.get(origin, 0)
        )

        if wait > 0:
            time.sleep(wait)

        last_request[origin] = time.monotonic()

        try:
            data, status, final_url = fetch(url)

            if data is None or status != 200:
                continue

            final_parts = urllib.parse.urlsplit(final_url)
            final_origin = (
                final_parts.scheme.lower()
                + "://"
                + final_parts.netloc.lower()
            )

            if final_origin != origin:
                continue

            parser = PageParser()
            parser.feed(data.decode("utf-8", errors="replace"))
            parser.close()

            title = " ".join(parser.title).strip() or final_url
            content = " ".join(parser.text).strip()

            if not content:
                continue

            documents.append({
                "title": title[:500],
                "url": final_url,
                "content": content[:50000],
                "domain": final_parts.netloc.lower(),
                "http_status": status
            })

            for link in parser.links[:MAX_LINKS]:
                absolute = urllib.parse.urljoin(final_url, link)
                absolute = urllib.parse.urldefrag(absolute)[0]

                if not validate_url(absolute):
                    continue

                link_parts = urllib.parse.urlsplit(absolute)

                link_origin = (
                    link_parts.scheme.lower()
                    + "://"
                    + link_parts.netloc.lower()
                )

                if (
                    link_origin == origin
                    and absolute not in visited
                    and absolute not in queue
                ):
                    queue.append(absolute)

        except Exception as exc:
            logger.warning(
                "Could not crawl %s: %s",
                url,
                exc
            )

    return documents
