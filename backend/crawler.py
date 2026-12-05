
import http.client
import ipaddress
import logging
import socket
import ssl
import time
import urllib.parse
import urllib.robotparser
from html.parser import HTMLParser

logger = logging.getLogger("findlyx.crawler")

USER_AGENT = "FINDLYXBot/1.0 (+https://findlyx.onrender.com)"

TIMEOUT = 10
MAX_BYTES = 1_000_000
MAX_PAGES = 10
MAX_LINKS = 30
MAX_SEEDS = 10
MAX_REDIRECTS = 5
DEFAULT_DELAY = 2.0
MAX_DELAY = 30.0


def _parse_url(url):
    """Parse and strictly validate the URL structure."""
    if not isinstance(url, str) or not url:
        raise ValueError("Invalid URL")

    if len(url) > 4096 or "\\" in url:
        raise ValueError("Invalid URL")

    if any(ord(char) < 32 or ord(char) == 127 for char in url):
        raise ValueError("Control characters are not allowed")

    parsed = urllib.parse.urlsplit(url)

    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Only HTTP and HTTPS are allowed")

    if not parsed.hostname:
        raise ValueError("Missing hostname")

    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Credentials in URLs are not allowed")

    host = parsed.hostname

    if "%" in host:
        raise ValueError("Scoped or encoded hostnames are not allowed")

    host = host.rstrip(".").lower()

    if not host or host == "localhost" or host.endswith(".localhost"):
        raise ValueError("Localhost is not allowed")

    try:
        ip = ipaddress.ip_address(host)
        hostname = str(ip)
    except ValueError:
        try:
            hostname = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValueError("Invalid hostname") from exc

    port = parsed.port
    expected_port = 443 if parsed.scheme.lower() == "https" else 80

    if port is not None and port != expected_port:
        raise ValueError("Non-standard ports are not allowed")

    return parsed, hostname, expected_port


def _is_public_ip(value):
    try:
        address = ipaddress.ip_address(value)

        if isinstance(address, ipaddress.IPv6Address):
            if address.ipv4_mapped is not None:
                return False

        return (
            address.is_global
            and not address.is_private
            and not address.is_loopback
            and not address.is_link_local
            and not address.is_multicast
            and not address.is_reserved
            and not address.is_unspecified
        )
    except ValueError:
        return False


def _resolve_public_addresses(hostname, port):
    """
    Resolve once and reject the hostname if ANY returned address
    is not globally routable. Connections use these exact IPs.
    """
    try:
        literal = ipaddress.ip_address(hostname)
        if not _is_public_ip(str(literal)):
            raise ValueError("Non-public IP address blocked")

        family = socket.AF_INET6 if literal.version == 6 else socket.AF_INET
        return [(family, str(literal))]

    except ValueError as exc:
        if str(exc) == "Non-public IP address blocked":
            raise

    try:
        results = socket.getaddrinfo(
            hostname,
            port,
            type=socket.SOCK_STREAM
        )
    except OSError as exc:
        raise ValueError("DNS resolution failed") from exc

    addresses = []

    for family, _, _, _, sockaddr in results:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue

        address = sockaddr[0]

        if not _is_public_ip(address):
            raise ValueError("DNS returned a non-public IP address")

        item = (family, str(ipaddress.ip_address(address)))

        if item not in addresses:
            addresses.append(item)

    if not addresses:
        raise ValueError("No usable public IP address found")

    return addresses


def _origin(parsed, hostname, port):
    """Return a normalized origin for same-origin checks."""
    host = f"[{hostname}]" if ":" in hostname else hostname
    return f"{parsed.scheme.lower()}://{host}:{port}"


def validate_url(url):
    """Return True only for structurally valid URLs resolving publicly."""
    try:
        parsed, hostname, port = _parse_url(url)
        _resolve_public_addresses(hostname, port)
        return True
    except Exception:
        return False


class PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection that connects to a previously validated IP."""

    def __init__(self, hostname, port, address):
        super().__init__(hostname, port, timeout=TIMEOUT)
        self.address = address

    def connect(self):
        self.sock = socket.create_connection(
            (self.address, self.port),
            self.timeout
        )


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to a validated IP with normal TLS checks."""

    def __init__(self, hostname, port, address):
        context = ssl.create_default_context()
        super().__init__(
            hostname,
            port,
            timeout=TIMEOUT,
            context=context
        )
        self.address = address

    def connect(self):
        raw_socket = socket.create_connection(
            (self.address, self.port),
            self.timeout
        )

        try:
            self.sock = self._context.wrap_socket(
                raw_socket,
                server_hostname=self.host
            )
        except Exception:
            raw_socket.close()
            raise


def _request(url, accept):
    """
    Make a direct request without environment proxies.
    DNS is resolved and checked, then the socket connects to
    one of those exact checked IP addresses.
    Redirects are manually validated and limited.
    """
    current_url = url
    original_origin = None

    for redirect_count in range(MAX_REDIRECTS + 1):
        parsed, hostname, port = _parse_url(current_url)
        current_origin = _origin(parsed, hostname, port)

        if original_origin is None:
            original_origin = current_origin
        elif current_origin != original_origin:
            raise ValueError("Cross-origin redirect blocked")

        addresses = _resolve_public_addresses(hostname, port)

        path = urllib.parse.quote(
            parsed.path or "/",
            safe="/%:@!$&'()*+,;=-._~"
        )

        if parsed.query:
            path += "?" + urllib.parse.quote(
                parsed.query,
                safe="/?%:@!$&'()*+,;=-._~"
            )

        host_header = f"[{hostname}]" if ":" in hostname else hostname

        if parsed.scheme.lower() == "https":
            host_header += ":443" if port != 443 else ""
        else:
            host_header += ":80" if port != 80 else ""

        last_error = None

        for family, address in addresses:
            connection = None

            try:
                if parsed.scheme.lower() == "https":
                    connection = PinnedHTTPSConnection(
                        hostname, port, address
                    )
                else:
                    connection = PinnedHTTPConnection(
                        hostname, port, address
                    )

                connection.putrequest("GET", path, skip_host=True)
                connection.putheader("Host", host_header)
                connection.putheader("User-Agent", USER_AGENT)
                connection.putheader("Accept", accept)
                connection.putheader("Accept-Encoding", "identity")
                connection.putheader("Connection", "close")
                connection.endheaders()

                response = connection.getresponse()
                status = response.status
                location = response.getheader("Location")

                if status in (301, 302, 303, 307, 308) and location:
                    response.read(MAX_BYTES + 1)
                    connection.close()

                    if redirect_count >= MAX_REDIRECTS:
                        raise ValueError("Too many redirects")

                    next_url = urllib.parse.urljoin(
                        current_url, location
                    )

                    next_parsed, next_host, next_port = _parse_url(
                        next_url
                    )

                    if _origin(
                        next_parsed, next_host, next_port
                    ) != original_origin:
                        raise ValueError("Cross-origin redirect blocked")

                    current_url = next_url
                    break

                data = response.read(MAX_BYTES + 1)

                if len(data) > MAX_BYTES:
                    raise ValueError("Response exceeds the size limit")

                headers = {
                    "content-type": response.getheader("Content-Type", "")
                }

                connection.close()
                return data, status, current_url, headers

            except Exception as exc:
                last_error = exc

                if connection is not None:
                    connection.close()

                # Do not retry a rejected redirect or oversized response.
                if isinstance(exc, ValueError):
                    raise

        else:
            if last_error:
                raise last_error
            raise ValueError("Could not connect to the public host")

        # A redirect was followed; continue with its validated URL.

    raise ValueError("Redirect processing failed")


def fetch(url):
    """Fetch a permitted HTML page."""
    data, status, final_url, headers = _request(
        url,
        "text/html"
    )

    content_type = headers.get("content-type", "").lower()

    if "text/html" not in content_type:
        return None, status, final_url

    if status != 200:
        return None, status, final_url

    return data, status, final_url


def fetch_robots(robots_url):
    """Fetch robots.txt using the same pinned and restricted transport."""
    data, status, final_url, _ = _request(
        robots_url,
        "text/plain,*/*"
    )

    return data, status, final_url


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
            if len(self.links) < MAX_LINKS:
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
    try:
        parsed, hostname, port = _parse_url(url)

        robots_url = urllib.parse.urlunsplit((
            parsed.scheme,
            parsed.netloc,
            "/robots.txt",
            "",
            ""
        ))

        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(robots_url)

        data, status, final_url = fetch_robots(robots_url)

        if status in (401, 403):
            return None, DEFAULT_DELAY

        if status == 404:
            parser.parse([])
            return parser, DEFAULT_DELAY

        if status != 200:
            return None, DEFAULT_DELAY

        original_parsed, original_host, original_port = _parse_url(
            robots_url
        )
        final_parsed, final_host, final_port = _parse_url(final_url)

        if _origin(
            original_parsed, original_host, original_port
        ) != _origin(final_parsed, final_host, final_port):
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
    """Crawl a small number of public pages while respecting robots.txt."""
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

        try:
            parsed_url, hostname, port = _parse_url(url)
            origin = _origin(parsed_url, hostname, port)

            # Resolve and validate before processing the URL.
            _resolve_public_addresses(hostname, port)

        except Exception:
            continue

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

            final_parts, final_host, final_port = _parse_url(final_url)

            final_origin = _origin(
                final_parts, final_host, final_port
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
                "domain": final_host.lower(),
                "http_status": status
            })

            for link in parser.links[:MAX_LINKS]:
                absolute = urllib.parse.urljoin(final_url, link)
                absolute = urllib.parse.urldefrag(absolute)[0]

                try:
                    link_parts, link_host, link_port = _parse_url(
                        absolute
                    )

                    link_origin = _origin(
                        link_parts, link_host, link_port
                    )

                    if link_origin != origin:
                        continue

                    if absolute in visited or absolute in queue:
                        continue

                    # Reject unsafe DNS answers before queueing.
                    _resolve_public_addresses(link_host, link_port)

                    queue.append(absolute)

                except Exception:
                    continue

        except Exception as exc:
            logger.warning(
                "Could not crawl %s: %s",
                url,
                exc
            )

    return documents
