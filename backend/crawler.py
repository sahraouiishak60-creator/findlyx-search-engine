import http.client
import ipaddress
import logging
import socket
import ssl
import time
import urllib.parse
import urllib.robotparser
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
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

# Sitemap discovery limits
MAX_SITEMAP_FILES = 3
MAX_SITEMAP_URLS = 50

SKIP_TAGS = {
    "script", "style", "noscript", "svg",
    "nav", "footer", "header", "aside",
    "form", "iframe", "template"
}


def _parse_url(url):
    if not isinstance(url, str) or not url:
        raise ValueError("Invalid URL")

    if len(url) > 4096 or "\\" in url:
        raise ValueError("Invalid URL")

    if any(ord(c) < 32 or ord(c) == 127 for c in url):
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
        raise ValueError("Encoded hostnames are not allowed")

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
            hostname, port, type=socket.SOCK_STREAM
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
    host = f"[{hostname}]" if ":" in hostname else hostname
    return f"{parsed.scheme.lower()}://{host}:{port}"


def _normalize_url(url):
    parsed, hostname, port = _parse_url(url)

    host = f"[{hostname}]" if ":" in hostname else hostname

    path = parsed.path or "/"
    path = urllib.parse.quote(
        urllib.parse.unquote(path),
        safe="/%:@!$&'()*+,;=-._~"
    )

    query = urllib.parse.quote(
        parsed.query,
        safe="/?%:@!$&'()*+,;=-._~"
    )

    return urllib.parse.urlunsplit((
        parsed.scheme.lower(),
        host,
        path,
        query,
        ""
    ))


def _normalize_same_origin(url, expected_origin):
    normalized = _normalize_url(url)
    parsed, hostname, port = _parse_url(normalized)

    if _origin(parsed, hostname, port) != expected_origin:
        raise ValueError("Cross-origin URL blocked")

    _resolve_public_addresses(hostname, port)
    return normalized


def validate_url(url):
    try:
        parsed, hostname, port = _parse_url(url)
        _resolve_public_addresses(hostname, port)
        return True
    except Exception:
        return False


class PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, hostname, port, address):
        super().__init__(hostname, port, timeout=TIMEOUT)
        self.address = address

    def connect(self):
        self.sock = socket.create_connection(
            (self.address, self.port), self.timeout
        )


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname, port, address):
        context = ssl.create_default_context()
        super().__init__(
            hostname, port, timeout=TIMEOUT, context=context
        )
        self.address = address

    def connect(self):
        raw_socket = socket.create_connection(
            (self.address, self.port), self.timeout
        )

        try:
            self.sock = self._context.wrap_socket(
                raw_socket, server_hostname=self.host
            )
        except Exception:
            raw_socket.close()
            raise


def _request(url, accept):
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

                if isinstance(exc, ValueError):
                    raise

        else:
            if last_error:
                raise last_error
            raise ValueError("Could not connect to public host")

    raise ValueError("Redirect processing failed")


def fetch(url):
    data, status, final_url, headers = _request(url, "text/html")
    content_type = headers.get("content-type", "").lower()

    if "text/html" not in content_type or status != 200:
        return None, status, final_url

    return data, status, final_url


def fetch_robots(robots_url):
    data, status, final_url, _ = _request(
        robots_url, "text/plain,*/*"
    )
    return data, status, final_url


def fetch_sitemap(sitemap_url):
    data, status, final_url, headers = _request(
        sitemap_url,
        "application/xml,text/xml,application/xhtml+xml,*/*"
    )

    content_type = headers.get("content-type", "").lower()

    if status != 200:
        return None, status, final_url

    if not any(
        value in content_type
        for value in ("xml", "text/plain", "octet-stream")
    ):
        return None, status, final_url

    return data, status, final_url


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = []
        self.text = []
        self.links = []
        self.description = ""
        self.base_href = None
        self.in_title = False
        self.skip_depth = 0
        self.skip_stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)

        if tag == "title":
            self.in_title = True

        if tag in SKIP_TAGS:
            self.skip_depth += 1
            self.skip_stack.append(tag)
            return

        if tag == "base" and attrs.get("href") and not self.base_href:
            self.base_href = attrs["href"]

        if tag == "meta":
            name = (attrs.get("name") or "").lower()

            if name == "description" and not self.description:
                self.description = attrs.get("content", "").strip()

        if tag == "a" and attrs.get("href"):
            if len(self.links) < MAX_LINKS:
                self.links.append(attrs["href"])

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

        if tag in SKIP_TAGS:
            if tag in self.skip_stack:
                index = len(self.skip_stack) - 1 - self.skip_stack[::-1].index(tag)
                self.skip_stack.pop(index)
                self.skip_depth = len(self.skip_stack)

    def handle_data(self, data):
        value = " ".join(data.split())

        if not value:
            return

        if self.in_title:
            self.title.append(value)

        if self.skip_depth == 0:
            self.text.append(value)


def get_robots(url):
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
            return None, DEFAULT_DELAY, []

        if status == 404:
            parser.parse([])
            return parser, DEFAULT_DELAY, []

        if status != 200:
            return None, DEFAULT_DELAY, []

        original_parsed, original_host, original_port = _parse_url(
            robots_url
        )
        final_parsed, final_host, final_port = _parse_url(final_url)

        if _origin(
            original_parsed, original_host, original_port
        ) != _origin(final_parsed, final_host, final_port):
            return None, DEFAULT_DELAY, []

        lines = data.decode("utf-8", errors="replace").splitlines()
        parser.parse(lines)

        delay = parser.crawl_delay("FINDLYXBot")

        if delay is None:
            delay = parser.crawl_delay("*")

        try:
            delay = float(delay or DEFAULT_DELAY)
        except (TypeError, ValueError):
            delay = DEFAULT_DELAY

        delay = max(DEFAULT_DELAY, min(delay, MAX_DELAY))

        sitemap_urls = []

        for line in lines:
            clean_line = line.split("#", 1)[0].strip()

            if ":" not in clean_line:
                continue

            name, value = clean_line.split(":", 1)

            if name.strip().lower() == "sitemap" and value.strip():
                sitemap_urls.append(value.strip())

        return parser, delay, sitemap_urls

    except Exception as exc:
        logger.warning(
            "Could not verify robots.txt for %s: %s", url, exc
        )
        return None, DEFAULT_DELAY, []


def _xml_local_name(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _read_sitemap_locations(data):
    """
    Return (kind, locations) for sitemap XML.
    kind is either 'urlset' or 'sitemapindex'.
    """
    try:
        root = ET.fromstring(
            data,
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True
        )
    except (ET.ParseError, DefusedXmlException, ValueError):
        return None, []

    kind = _xml_local_name(root.tag)

    if kind not in ("urlset", "sitemapindex"):
        return None, []

    locations = []

    for element in root.iter():
        if _xml_local_name(element.tag) != "loc":
            continue

        value = (element.text or "").strip()

        if value and len(locations) < MAX_SITEMAP_URLS:
            locations.append(value)

    return kind, locations


def discover_sitemap_urls(
    origin,
    declared_sitemaps,
    robots,
    delay,
    last_request
):
    """
    Discover same-origin page URLs from a bounded number
    of sitemap files. This function never crawls pages.
    """
    sitemap_queue = []
    seen_sitemaps = set()
    discovered_pages = []

    candidates = declared_sitemaps[:MAX_SITEMAP_FILES]

    if not candidates:
        candidates = [origin + "/sitemap.xml"]

    for candidate in candidates:
        try:
            normalized = _normalize_same_origin(candidate, origin)

            if (
                normalized not in seen_sitemaps
                and len(seen_sitemaps) < MAX_SITEMAP_FILES
            ):
                seen_sitemaps.add(normalized)
                sitemap_queue.append(normalized)

        except Exception:
            continue

    files_attempted = 0

    while (
        sitemap_queue
        and files_attempted < MAX_SITEMAP_FILES
    ):
        sitemap_url = sitemap_queue.pop(0)

        if not robots.can_fetch(USER_AGENT, sitemap_url):
            continue

        wait = delay - (
            time.monotonic() - last_request.get(origin, 0)
        )

        if wait > 0:
            time.sleep(wait)

        last_request[origin] = time.monotonic()

        # Count every network attempt, including failed requests.
        files_attempted += 1

        try:
            data, status, final_url = fetch_sitemap(sitemap_url)

            if data is None or status != 200:
                continue

            final_sitemap = _normalize_same_origin(
                final_url, origin
            )

            kind, locations = _read_sitemap_locations(data)

            if not kind:
                continue

            for location in locations:
                try:
                    absolute = urllib.parse.urljoin(
                        final_sitemap, location
                    )

                    normalized = _normalize_same_origin(
                        absolute, origin
                    )

                    if kind == "sitemapindex":
                        if (
                            normalized not in seen_sitemaps
                            and len(seen_sitemaps) < MAX_SITEMAP_FILES
                        ):
                            seen_sitemaps.add(normalized)
                            sitemap_queue.append(normalized)

                    elif kind == "urlset":
                        if (
                            robots.can_fetch(USER_AGENT, normalized)
                            and normalized not in discovered_pages
                            and len(discovered_pages) < MAX_SITEMAP_URLS
                        ):
                            discovered_pages.append(normalized)

                except Exception:
                    continue

        except Exception as exc:
            logger.warning(
                "Could not read sitemap %s: %s",
                sitemap_url,
                exc
            )

    return discovered_pages


def crawl(seed_urls):
    queue = []

    for seed in seed_urls[:MAX_SEEDS]:
        try:
            normalized = _normalize_url(seed)

            if normalized not in queue:
                queue.append(normalized)

        except Exception:
            continue

    visited = set()
    robots_cache = {}
    last_request = {}
    sitemap_checked = set()
    documents = []

    while queue and len(documents) < MAX_PAGES:
        url = queue.pop(0)

        if url in visited:
            continue

        visited.add(url)

        try:
            parsed_url, hostname, port = _parse_url(url)
            origin = _origin(parsed_url, hostname, port)
            _resolve_public_addresses(hostname, port)

        except Exception:
            continue

        if origin not in robots_cache:
            robots_cache[origin] = get_robots(url)

            # robots.txt is also a request to this host.
            last_request[origin] = time.monotonic()

        robots, delay, declared_sitemaps = robots_cache[origin]

        if robots is None:
            continue

        # Discover sitemap URLs once per origin.
        if origin not in sitemap_checked:
            sitemap_checked.add(origin)

            sitemap_pages = discover_sitemap_urls(
                origin,
                declared_sitemaps,
                robots,
                delay,
                last_request
            )

            for sitemap_page in sitemap_pages:
                if (
                    sitemap_page not in visited
                    and sitemap_page not in queue
                ):
                    queue.append(sitemap_page)

        if not robots.can_fetch(USER_AGENT, url):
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

            if _origin(
                final_parts, final_host, final_port
            ) != origin:
                continue

            parser = PageParser()
            parser.feed(data.decode("utf-8", errors="replace"))
            parser.close()

            title = " ".join(parser.title).strip() or final_url
            content = " ".join(parser.text).strip()
            description = " ".join(parser.description.split())

            if not content:
                continue

            documents.append({
                "title": title[:500],
                "url": _normalize_url(final_url),
                "content": content[:50000],
                "domain": final_host.lower(),
                "http_status": status,
                "description": description[:1000]
            })

            base_url = final_url

            if parser.base_href:
                try:
                    candidate_base = urllib.parse.urljoin(
                        final_url, parser.base_href
                    )
                    candidate_base = _normalize_url(candidate_base)

                    base_parts, base_host, base_port = _parse_url(
                        candidate_base
                    )

                    if _origin(
                        base_parts, base_host, base_port
                    ) == origin:
                        _resolve_public_addresses(
                            base_host, base_port
                        )
                        base_url = candidate_base

                except Exception:
                    base_url = final_url

            for link in parser.links[:MAX_LINKS]:
                try:
                    absolute = urllib.parse.urljoin(base_url, link)
                    absolute = _normalize_url(absolute)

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

                    _resolve_public_addresses(
                        link_host, link_port
                    )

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
