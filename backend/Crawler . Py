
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
DEFAULT_DELAY = 2.0


def validate_url(url):
    """Allow public HTTP/HTTPS URLs only."""
    try:
        parsed = urllib.parse.urlparse(url)

        if parsed.scheme not in ("http", "https"):
            return False

        if not parsed.hostname or parsed.username or parsed.password:
            return False

        host = parsed.hostname.lower()

        if host == "localhost" or host.endswith(".localhost"):
            return False

        addresses = socket.getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM
        )

        if not addresses:
            return False

        for address in addresses:
            ip = ipaddress.ip_address(address[4][0])
            if not ip.is_global:
                return False

        return True

    except Exception:
        return False


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not validate_url(newurl):
            raise urllib.error.URLError("Redirect to a non-public address blocked")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(SafeRedirectHandler)


def fetch(url):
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
    parsed = urllib.parse.urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"

    parser = urllib.robotparser.RobotFileParser()
    parser.set_url(robots_url)

    try:
        data, status, _ = fetch(robots_url)

        if status in (401, 403):
            return None, DEFAULT_DELAY

        if data is None:
            return parser, DEFAULT_DELAY

        parser.parse(data.decode("utf-8", errors="replace").splitlines())

        delay = parser.crawl_delay("FINDLYXBot")
        if delay is None:
            delay = parser.crawl_delay("*")

        delay = max(DEFAULT_DELAY, float(delay or DEFAULT_DELAY))
        return parser, min(delay, 30.0)

    except Exception:
        # If robots.txt cannot be checked, do not crawl this host.
        return None, DEFAULT_DELAY


def crawl(seed_urls):
    queue = list(dict.fromkeys(seed_urls))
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

        parsed_url = urllib.parse.urlparse(url)
        host = parsed_url.netloc.lower()

        if host not in robots_cache:
            robots_cache[host] = get_robots(url)

        robots, delay = robots_cache[host]

        if robots is None:
            continue

        if not robots.can_fetch("FINDLYXBot", url):
            continue

        wait = delay - (time.time() - last_request.get(host, 0))
        if wait > 0:
            time.sleep(wait)

        try:
            data, status, final_url = fetch(url)
            last_request[host] = time.time()

            if data is None or status != 200:
                continue

            final_host = urllib.parse.urlparse(final_url).netloc.lower()

            if final_host != host:
                continue

            parser = PageParser()
            parser.feed(data.decode("utf-8", errors="replace"))

            title = " ".join(parser.title).strip() or final_url
            content = " ".join(parser.text).strip()

            if not content:
                continue

            documents.append({
                "title": title[:500],
                "url": final_url,
                "content": content[:50000],
                "domain": final_host,
                "http_status": status
            })

            for link in parser.links[:MAX_LINKS]:
                absolute = urllib.parse.urljoin(final_url, link)
                absolute = urllib.parse.urldefrag(absolute)[0]
                link_parts = urllib.parse.urlparse(absolute)

                if (
                    link_parts.netloc.lower() == final_host
                    and link_parts.scheme in ("http", "https")
                    and absolute not in visited
                    and absolute not in queue
                ):
                    queue.append(absolute)

        except Exception as exc:
            logger.warning("Could not crawl %s: %s", url, exc)

    return documents
