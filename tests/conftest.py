"""Shared fixtures: a local multi-page site and an isolated agent config."""

from __future__ import annotations

import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from hba.config import AgentConfig, BrainConfig, BrowserConfig, MemoryConfig, SafetyConfig

INDEX = """<!doctype html>
<html><head><title>Test Shop</title></head>
<body>
  <h1>Test Shop</h1>
  <nav>
    <a href="/table">Products table</a>
    <a href="/files">Downloads</a>
  </nav>
  <form method="get" action="/dashboard">
    <label for="email">Email</label>
    <input id="email" name="email" type="email" placeholder="Email" />
    <label for="password">Password</label>
    <input id="password" name="password" type="password" placeholder="Password" />
    <button type="submit" id="signin">Sign in</button>
  </form>
  <button id="alert" onclick="alert('hello')">Show alert</button>
  <button id="later" onclick="setTimeout(function(){document.getElementById('late').textContent='Loaded after delay'}, 400)">Load later</button>
  <p id="late">Not loaded</p>
  <label for="doc">Upload document</label>
  <input id="doc" type="file" name="doc" />
  <button id="newtab" onclick="window.open('/files','_blank')">Open new tab</button>
</body></html>
"""

TABLE = """<!doctype html>
<html><head><title>Products</title></head><body>
  <h1>Products</h1>
  <table id="products">
    <thead><tr><th>Name</th><th>Price</th></tr></thead>
    <tbody>
      <tr><td>Widget</td><td>$19</td></tr>
      <tr><td>Gadget</td><td>$29</td></tr>
      <tr><td>Doohickey</td><td>$39</td></tr>
    </tbody>
  </table>
  <a href="/">Back home</a>
</body></html>
"""

FILES = """<!doctype html>
<html><head><title>Files</title></head><body>
  <h1>Files</h1>
  <a id="dl" href="/report.csv" download>Download report</a>
  <a href="/">Back home</a>
</body></html>
"""


JS = """<!doctype html>
<html><head><title>JS</title></head><body>
  <h1>JS page</h1>
  <button id="load" onclick="fetch('/api/products').then(function(r){return r.json()}).then(function(d){document.getElementById('out').textContent=d.products[0].name})">Load products</button>
  <p id="out">Nothing yet</p>
</body></html>
"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence the test output
        pass

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/":
            return self._send(INDEX, "text/html")
        if parsed.path == "/table":
            return self._send(TABLE, "text/html")
        if parsed.path == "/files":
            return self._send(FILES, "text/html")
        if parsed.path == "/dashboard":
            email = parse_qs(parsed.query).get("email", ["guest"])[0]
            body = f"<html><head><title>Dashboard</title></head><body><h1 id='welcome'>Welcome, {email}</h1><a href='/'>Log out</a></body></html>"
            return self._send(body, "text/html")
        if parsed.path == "/api/products":
            import json

            payload = json.dumps({"products": [{"name": "Widget", "price": 19}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return None
        if parsed.path == "/js":
            return self._send(JS, "text/html")
        if parsed.path == "/report.csv":
            payload = b"name,price\nWidget,19\nGadget,29\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Disposition", 'attachment; filename="report.csv"')
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return None
        self.send_error(404)

    def _send(self, body: str, content_type: str) -> None:
        payload = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture(scope="session")
def site_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def agent_config(tmp_path: Path) -> AgentConfig:
    """Config isolated to tmp_path, private network access allowed for the test site."""
    return AgentConfig(
        max_steps=12,
        max_runtime_s=120,
        browser=BrowserConfig(
            headless=True,
            humanize=True,
            stealth=True,
            action_timeout_ms=8000,
            navigation_timeout_ms=15000,
            screenshots_dir=tmp_path / "screens",
        ),
        brain=BrainConfig(model="test-model", api_key=None),
        memory=MemoryConfig(
            db_path=tmp_path / "memory.db",
            skills_dir=tmp_path / "skills",
            runs_dir=tmp_path / "runs",
        ),
        safety=SafetyConfig(
            block_private_networks=False,
            max_actions_per_minute=1000,
        ),
    )


@pytest.fixture
def browser_config(agent_config: AgentConfig) -> BrowserConfig:
    return replace(agent_config.browser)
