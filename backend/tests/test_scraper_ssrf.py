"""SSRF protection of the recipe URL import."""
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import ip_address

import pytest

from app.services import scraper

PUBLIC_IP = "93.184.215.14"


def _fake_dns(monkeypatch, table):
    def getaddrinfo(host, port, *args, **kwargs):
        if host not in table:
            raise socket.gaierror("unknown host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in table[host]]

    monkeypatch.setattr(scraper.socket, "getaddrinfo", getaddrinfo)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",
        "100.64.0.1",
        "224.0.0.1",
        "::1",
        "::",
        "fe80::1",
        "fd00::1",
        "::ffff:127.0.0.1",
        "2002:7f00:1::",
    ],
)
def test_internal_addresses_are_not_public(address):
    assert not scraper._is_public_address(ip_address(address))


@pytest.mark.parametrize("address", [PUBLIC_IP, "2606:4700:4700::1111"])
def test_public_addresses_are_allowed(address):
    assert scraper._is_public_address(ip_address(address))


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/", "http://", "http://unknown.invalid/"])
def test_unusable_urls_are_rejected(monkeypatch, url):
    _fake_dns(monkeypatch, {})
    with pytest.raises(ValueError):
        scraper._validate_url(url)


def test_one_internal_address_blocks_the_host(monkeypatch):
    _fake_dns(monkeypatch, {"mixed.test": [PUBLIC_IP, "127.0.0.1"]})
    with pytest.raises(ValueError, match="not allowed"):
        scraper._validate_url("http://mixed.test/")


def test_validated_url_is_pinned_and_normalised(monkeypatch):
    _fake_dns(monkeypatch, {"example.com": [PUBLIC_IP]})
    assert scraper._validate_url("https://user:pw@Example.com./a?b=1") == (
        "https://example.com/a?b=1",
        f"example.com:443:{PUBLIC_IP}",
    )
    assert scraper._validate_url("http://example.com:8080/") == (
        "http://example.com:8080/",
        f"example.com:8080:{PUBLIC_IP}",
    )


# ── Against real local servers ───────────────────────────────────────────────
# 127.0.0.2 plays the public host, 127.0.0.1 the internal one.


@pytest.fixture
def server(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            port = self.server.server_port
            targets = {
                "/to-internal": f"http://127.0.0.1:{port}/page",
                "/relative": "/page",
                "/loop": "/loop",
                "/set-cookie": "/needs-cookie",
            }
            if self.path in targets:
                self.send_response(302)
                self.send_header("Location", targets[self.path])
                if self.path == "/set-cookie":
                    self.send_header("Set-Cookie", "gate=open; Path=/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = b"INTERNAL" if self.server.server_address[0] == "127.0.0.1" else b"PUBLIC"
            if self.path == "/needs-cookie" and "gate=open" not in self.headers.get("Cookie", ""):
                body = b"NO COOKIE"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    public = HTTPServer(("127.0.0.2", 0), Handler)
    internal = HTTPServer(("127.0.0.1", public.server_port), Handler)
    servers = (public, internal)
    for srv in servers:
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    monkeypatch.setattr(scraper, "_is_public_address", lambda addr: str(addr) == "127.0.0.2")
    yield public.server_port
    for srv in servers:
        srv.shutdown()
        srv.server_close()


def test_redirect_to_internal_address_is_blocked(server):
    with pytest.raises(ValueError, match="not allowed"):
        scraper._fetch_html(f"http://127.0.0.2:{server}/to-internal")


def test_relative_redirect_is_followed(server):
    assert scraper._fetch_html(f"http://127.0.0.2:{server}/relative") == "PUBLIC"


def test_cookies_survive_redirects(server):
    assert scraper._fetch_html(f"http://127.0.0.2:{server}/set-cookie") == "PUBLIC"


def test_each_hop_is_pinned_to_its_own_address(server, monkeypatch):
    _fake_dns(monkeypatch, {"first.invalid": ["127.0.0.2"], "second.invalid": ["127.0.0.2"]})
    with scraper.cffi_requests.Session() as session:
        for host in ("first.invalid", "second.invalid", "first.invalid"):
            resp = scraper._get_public(session, f"http://{host}:{server}/relative")
            assert resp.text == "PUBLIC"


def test_redirect_loop_ends(server):
    with pytest.raises(ValueError, match="Too many redirects"):
        scraper._fetch_html(f"http://127.0.0.2:{server}/loop")


def test_disabled_protection_follows_redirects(server):
    assert scraper._fetch_html(f"http://127.0.0.2:{server}/to-internal", check_ssrf=False) == "INTERNAL"


def test_request_uses_the_checked_address(server, monkeypatch):
    # The name exists only in the fake DNS: the request can succeed only when
    # curl connects to the pinned address instead of resolving again.
    _fake_dns(monkeypatch, {"rebind.invalid": ["127.0.0.2"]})
    assert scraper._fetch_html(f"http://rebind.invalid:{server}/page") == "PUBLIC"
