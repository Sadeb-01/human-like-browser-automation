"""Browser session: lifecycle, perception snapshots and page actions.

Why element ids instead of pixel coordinates: a VLM grounding a click at
(x=812, y=431) is wrong the moment the page scrolls, a banner appears or the
viewport differs from the screenshot. Each snapshot therefore tags every
interactive element with ``data-hba-id`` and the agent acts on ids, while the
pointer still moves along a human-like curve to the element's centre.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import shutil
import subprocess
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from hba.config import BrowserConfig
from hba.errors import BrowserError
from hba.humanize import CDPHumanizer, build_humanizer
from hba.logging_setup import system_logger

FINGERPRINT_JS = Path(__file__).with_name("fingerprint.js")

_UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]

# Injected once per page. Tags interactive elements and reports them.
_SNAPSHOT_JS = r"""
(maxElements) => {
  const SELECTOR = [
    'a[href]', 'button', 'input', 'textarea', 'select', 'summary',
    '[contenteditable="true"]', '[role="button"]', '[role="link"]', '[role="textbox"]',
    '[role="checkbox"]', '[role="radio"]', '[role="combobox"]', '[role="menuitem"]',
    '[role="tab"]', '[role="switch"]', '[role="option"]', '[onclick]'
  ].join(',');

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (!style || style.visibility === 'hidden' || style.display === 'none' || style.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };

  const label = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    const labelledby = el.getAttribute('aria-labelledby');
    if (labelledby) {
      const parts = labelledby.split(/\s+/).map(id => {
        const n = document.getElementById(id); return n ? n.innerText : '';
      }).filter(Boolean);
      if (parts.length) return parts.join(' ').trim();
    }
    const tag = el.tagName.toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      const ph = el.getAttribute('placeholder');
      if (ph) return ph.trim();
      const val = el.value;
      if (el.type === 'submit' || el.type === 'button') return (val || '').trim();
      const id = el.id;
      if (id) {
        const lab = document.querySelector('label[for="' + CSS.escape(id) + '"]');
        if (lab) return lab.innerText.trim();
      }
    }
    const text = (el.innerText || el.textContent || '').trim();
    if (text) return text;
    return (el.getAttribute('title') || el.getAttribute('alt') || el.getAttribute('name') || '').trim();
  };

  // Reset ids from the previous snapshot so they always reflect this view.
  document.querySelectorAll('[data-hba-id]').forEach(el => el.removeAttribute('data-hba-id'));

  const nodes = Array.from(document.querySelectorAll(SELECTOR)).filter(isVisible);
  const elements = [];
  const vw = window.innerWidth, vh = window.innerHeight;
  let idx = 0;
  for (const el of nodes) {
    if (idx >= maxElements) break;
    const r = el.getBoundingClientRect();
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' ? 'button'
      : tag === 'input' ? (type === 'checkbox' ? 'checkbox' : type === 'radio' ? 'radio' : 'input')
      : tag === 'select' ? 'combobox' : tag === 'textarea' ? 'textbox' : tag);
    const item = {
      id: idx,
      tag: tag,
      role: role,
      type: type,
      name: label(el).slice(0, 120),
      value: (tag === 'input' || tag === 'textarea' || tag === 'select') && type !== 'password'
        ? String(el.value || '').slice(0, 80) : '',
      href: tag === 'a' ? (el.getAttribute('href') || '').slice(0, 200) : '',
      disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
      checked: !!el.checked,
      inViewport: r.top < vh && r.bottom > 0,
      x: Math.round(r.left + r.width / 2),
      y: Math.round(r.top + r.height / 2),
      w: Math.round(r.width),
      h: Math.round(r.height),
    };
    el.setAttribute('data-hba-id', String(idx));
    elements.push(item);
    idx++;
  }

  const text = (document.body ? document.body.innerText : '') || '';
  return {
    url: location.href,
    title: document.title,
    viewport: { width: vw, height: vh },
    scroll: { x: Math.round(window.scrollX), y: Math.round(window.scrollY),
              pageHeight: Math.round(document.body ? document.body.scrollHeight : 0) },
    elements: elements,
    text: text.slice(0, 20000),
    iframeCount: document.querySelectorAll('iframe').length,
  };
}
"""


_MARK_JS = """
(marks) => {
  document.getElementById('hba-marks')?.remove();
  const root = document.createElement('div');
  root.id = 'hba-marks';
  root.style.cssText = 'position:fixed;inset:0;z-index:2147483647;pointer-events:none';
  for (const m of marks) {
    const box = document.createElement('div');
    box.style.cssText = `position:absolute;left:${m.x}px;top:${m.y}px;width:${m.w}px;height:${m.h}px;` +
      'border:2px solid #ff0055;box-sizing:border-box;background:rgba(255,0,85,0.05)';
    const label = document.createElement('span');
    label.textContent = m.id;
    label.style.cssText = 'position:absolute;left:-2px;top:-18px;background:#ff0055;color:#fff;' +
      'font:bold 12px monospace;padding:1px 4px;border-radius:2px';
    box.appendChild(label);
    root.appendChild(box);
  }
  document.body.appendChild(root);
  return marks.length;
}
"""

_CLEAR_MARKS_JS = "() => { document.getElementById('hba-marks')?.remove(); return true; }"


@dataclass
class NetworkEntry:
    """A JSON response the page fetched — usually cleaner than the DOM."""
    url: str
    method: str
    status: int
    body: Any
    ts: float

    def describe(self, max_chars: int = 1200) -> str:
        try:
            body = json.dumps(self.body, ensure_ascii=False)
        except (TypeError, ValueError):
            body = str(self.body)
        if len(body) > max_chars:
            body = body[:max_chars] + " …"
        return f"[{self.status}] {self.method} {self.url}\n{body}"


@dataclass
class Element:
    id: int
    tag: str
    role: str
    name: str
    type: str = ""
    value: str = ""
    href: str = ""
    disabled: bool = False
    checked: bool = False
    in_viewport: bool = True
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0

    def describe(self) -> str:
        bits = [f"[{self.id}]", self.role or self.tag]
        if self.name:
            bits.append(f'"{self.name}"')
        if self.value:
            bits.append(f'value="{self.value}"')
        if self.checked:
            bits.append("(checked)")
        if self.disabled:
            bits.append("(disabled)")
        if self.href and self.href not in ("#",):
            bits.append(f"-> {self.href}")
        if not self.in_viewport:
            bits.append("(offscreen)")
        return " ".join(bits)


@dataclass
class Snapshot:
    url: str
    title: str
    elements: list[Element] = field(default_factory=list)
    text: str = ""
    scroll: dict[str, int] = field(default_factory=dict)
    viewport: dict[str, int] = field(default_factory=dict)
    iframe_count: int = 0
    dialog: dict[str, Any] | None = None
    open_tabs: int = 1

    def element(self, element_id: int) -> Element:
        for el in self.elements:
            if el.id == element_id:
                return el
        raise BrowserError(f"Element [{element_id}] is not in the current snapshot")

    def _header(self, open_tabs: int = 1) -> list[str]:
        lines = [f"URL: {self.url}", f"Title: {self.title}"]
        if self.scroll:
            lines.append(
                f"Scroll: y={self.scroll.get('y', 0)} of {self.scroll.get('pageHeight', 0)} "
                f"| viewport {self.viewport.get('width')}x{self.viewport.get('height')}"
            )
        if self.dialog:
            lines.append(f"DIALOG OPEN: [{self.dialog.get('type')}] {self.dialog.get('message')!r}")
        return lines

    def render_diff(self, previous: Snapshot) -> tuple[str, float]:
        """Render only what changed since ``previous``.

        Returns the text and the fraction of elements that changed, so the caller
        can fall back to a full render when the page was rewritten.
        """
        prev_by_id = {e.id: e for e in previous.elements}
        cur_by_id = {e.id: e for e in self.elements}
        changed = [e for e in self.elements if e.id not in prev_by_id or e.describe() != prev_by_id[e.id].describe()]
        removed = [i for i in prev_by_id if i not in cur_by_id]
        stable = [e for e in self.elements if e not in changed]
        ratio = len(changed) / max(len(self.elements), 1)

        lines = self._header()
        if self.url != previous.url:
            lines.append("(page changed)")
        lines.append(f"Changed since last step: {len(changed)} of {len(self.elements)}")
        for el in changed:
            lines.append("  " + el.describe())
        if removed:
            lines.append("Removed: " + ", ".join(f"[{i}]" for i in removed))
        if stable:
            lines.append(f"Unchanged ({len(stable)}), still clickable by id:")
            for element in stable[:80]:
                lines.append(f"  [{element.id}] {element.name[:40]}")
            if len(stable) > 80:
                lines.append(f"  …{len(stable) - 80} more unchanged")
        if self.text and self.text != previous.text:
            snippet = " ".join(self.text.split())
            lines.append("Page text: " + (snippet[:800] + " …" if len(snippet) > 800 else snippet))
        return "\n".join(lines), ratio

    def render(self, max_text: int = 1500) -> str:
        """Compact, token-efficient description for the model."""
        lines = [f"URL: {self.url}", f"Title: {self.title}"]
        if self.open_tabs > 1:
            lines.append(f"Open tabs: {self.open_tabs}")
        if self.scroll:
            pct = 0
            if self.scroll.get("pageHeight"):
                pct = int(100 * self.scroll.get("y", 0) / max(self.scroll["pageHeight"] - self.viewport.get("height", 900), 1))
            lines.append(
                f"Scroll: y={self.scroll.get('y', 0)} of {self.scroll.get('pageHeight', 0)} (~{pct}%) "
                f"| viewport {self.viewport.get('width')}x{self.viewport.get('height')}"
            )
        if self.dialog:
            lines.append(f"DIALOG OPEN: [{self.dialog.get('type')}] {self.dialog.get('message')!r}")
        if self.iframe_count:
            lines.append(f"Iframes: {self.iframe_count} (content not included)")
        lines.append("Interactive elements:")
        if not self.elements:
            lines.append("  (none found)")
        for el in self.elements:
            lines.append("  " + el.describe())
        if self.text.strip():
            snippet = " ".join(self.text.split())
            if len(snippet) > max_text:
                snippet = snippet[:max_text] + " …"
            lines.append("Page text: " + snippet)
        return "\n".join(lines)


class BrowserSession:
    """Owns the Playwright browser, context, page and input humanizer."""

    def __init__(self, config: BrowserConfig | None = None, on_download: Callable[[Path], None] | None = None) -> None:
        self.config = config or BrowserConfig()
        self.on_download = on_download

        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._xvfb: subprocess.Popen | None = None
        self._humanizer: CDPHumanizer | None = None
        self._dialog: dict[str, Any] | None = None
        self._downloads: list[Path] = []
        self._network: deque[NetworkEntry] = deque(maxlen=self.config.network_log_size)
        self._started = False
        self._proxy = self.config.proxy

    # ------------------------------------------------------------------ lifecycle
    @property
    def page(self):
        if self._page is None:
            raise BrowserError("Browser not started; call await session.start() first")
        return self._page

    @property
    def context(self):
        if self._context is None:
            raise BrowserError("Browser not started")
        return self._context

    @property
    def humanizer(self) -> CDPHumanizer:
        if self._humanizer is None:
            raise BrowserError("Browser not started")
        return self._humanizer

    @property
    def downloads(self) -> list[Path]:
        return list(self._downloads)

    async def start(self) -> None:
        if self._started:
            return

        if self.config.use_xvfb:
            self._start_xvfb()

        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        launch_args: dict[str, Any] = {
            "headless": self.config.headless,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--no-sandbox" if os.geteuid() == 0 else "--disable-features=Translate",
            ],
        }
        if self.config.channel:
            launch_args["channel"] = self.config.channel
        if self._proxy:
            launch_args["proxy"] = {"server": self._proxy}

        engine = getattr(self._playwright, self.config.browser_type)
        try:
            self._browser = await engine.launch(**launch_args)
        except Exception as exc:  # pragma: no cover - depends on host install
            raise BrowserError(
                f"Could not launch {self.config.browser_type}: {exc}. "
                "Run `python -m playwright install chromium`."
            ) from exc

        context_args: dict[str, Any] = {
            "viewport": {"width": self.config.viewport_width, "height": self.config.viewport_height},
            "locale": self.config.locale,
            "timezone_id": self.config.timezone,
            "user_agent": self.config.user_agent or random.choice(_UA_POOL),
            "accept_downloads": True,
        }
        if self.config.storage_state and Path(self.config.storage_state).exists():
            context_args["storage_state"] = str(self.config.storage_state)

        self._context = await self._browser.new_context(**context_args)
        self._context.set_default_timeout(self.config.action_timeout_ms)
        self._context.set_default_navigation_timeout(self.config.navigation_timeout_ms)

        if self.config.stealth and FINGERPRINT_JS.exists():
            await self._context.add_init_script(FINGERPRINT_JS.read_text(encoding="utf-8"))

        self._page = await self._context.new_page()
        self._page.on("dialog", self._handle_dialog)
        self._page.on("download", self._handle_download)
        if self.config.capture_network:
            self._page.on("response", self._handle_response)

        self._humanizer = build_humanizer(
            self._page,
            use_os_input=self.config.use_os_input,
            enabled=self.config.humanize,
        )
        self._started = True
        system_logger.info(
            "Browser started (%s, headless=%s, proxy=%s, stealth=%s)",
            self.config.browser_type,
            self.config.headless,
            bool(self._proxy),
            self.config.stealth,
        )

    def _start_xvfb(self) -> None:
        if shutil.which("Xvfb") is None:
            raise BrowserError("Xvfb is not installed; install it or set HBA_USE_XVFB=0")
        self._xvfb = subprocess.Popen(
            ["Xvfb", self.config.xvfb_display, "-screen", "0",
             f"{self.config.xvfb_width}x{self.config.xvfb_height}x24"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.environ["DISPLAY"] = self.config.xvfb_display
        time.sleep(1.0)
        system_logger.info("Xvfb started on %s", self.config.xvfb_display)

    async def close(self) -> None:
        if self._context is not None:
            try:
                if self.config.storage_state:
                    Path(self.config.storage_state).parent.mkdir(parents=True, exist_ok=True)
                    await self._context.storage_state(path=str(self.config.storage_state))
            except Exception as exc:  # pragma: no cover
                system_logger.warning("Could not save storage state: %s", exc)
        for closer in (self._context, self._browser):
            if closer is not None:
                try:
                    await closer.close()
                except Exception:  # pragma: no cover
                    pass
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:  # pragma: no cover
                pass
        if self._xvfb is not None:
            self._xvfb.terminate()
            try:
                self._xvfb.wait(timeout=5)
            except subprocess.TimeoutExpired:  # pragma: no cover
                self._xvfb.kill()
        self._started = False
        system_logger.info("Browser closed")

    # ------------------------------------------------------------------ events
    def _handle_dialog(self, dialog) -> None:
        """Record the dialog and resolve it according to the configured policy.

        Playwright dismisses a dialog automatically when the handler returns
        without answering it, so the decision has to be made here rather than
        later from a tool call.
        """
        self._dialog = {
            "type": dialog.type,
            "message": dialog.message,
            "default": dialog.default_value,
            "action": self.config.dialog_policy,
        }
        system_logger.info("Dialog %s: %r -> %s", dialog.type, dialog.message, self.config.dialog_policy)
        # accept()/dismiss() are coroutines; calling them without awaiting
        # leaves the dialog open and the triggering click hangs until timeout.
        action = dialog.accept() if self.config.dialog_policy == "accept" else dialog.dismiss()
        try:
            asyncio.ensure_future(action)
        except Exception as exc:  # pragma: no cover
            system_logger.warning("Could not resolve dialog: %s", exc)

    def _handle_response(self, response) -> None:
        """Record JSON responses so the agent can read data instead of scraping it."""
        try:
            content_type = (response.headers or {}).get("content-type", "")
            if "json" not in content_type.lower():
                return
            length = int((response.headers or {}).get("content-length", 0) or 0)
            if length > self.config.network_max_body_bytes:
                return
        except Exception:  # pragma: no cover - malformed headers
            return

        async def _store() -> None:
            try:
                body = await response.json()
            except Exception:
                return
            self._network.append(
                NetworkEntry(
                    url=response.url,
                    method=response.request.method,
                    status=response.status,
                    body=body,
                    ts=time.time(),
                )
            )

        asyncio.ensure_future(_store())

    def network_entries(self, limit: int = 10, url_contains: str = "") -> list[NetworkEntry]:
        entries = [e for e in self._network if url_contains.lower() in e.url.lower()]
        return entries[-limit:]

    def clear_network(self) -> None:
        self._network.clear()

    def _handle_download(self, download) -> None:
        target_dir = Path("./downloads")
        target_dir.mkdir(exist_ok=True)
        path = target_dir / (download.suggested_filename or "download.bin")

        async def _save() -> None:
            try:
                await download.save_as(str(path))
                self._downloads.append(path)
                system_logger.info("Download saved to %s", path)
                if self.on_download:
                    self.on_download(path)
            except Exception as exc:  # pragma: no cover
                system_logger.warning("Download failed: %s", exc)

        asyncio.create_task(_save())

    # ------------------------------------------------------------------ navigation
    async def goto(self, url: str) -> None:
        if not url.startswith(("http://", "https://", "about:")):
            url = "https://" + url
        try:
            await self.page.goto(url, wait_until=self.config.navigation_wait_until)
        except Exception as exc:
            raise BrowserError(f"Navigation to {url} failed: {exc}") from exc
        await self._settle()

    async def _settle(self, timeout_ms: int = 2500) -> None:
        """Give the page a moment to finish client-side rendering."""
        try:
            await self.page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
        except Exception:
            pass
        try:
            await self.page.wait_for_timeout(random.uniform(150, 400))
        except Exception:
            pass

    async def back(self) -> None:
        await self.page.go_back(wait_until=self.config.navigation_wait_until)
        await self._settle()

    # ------------------------------------------------------------------ perception
    async def snapshot(self) -> Snapshot:
        try:
            data = await self.page.evaluate(_SNAPSHOT_JS, 400)
        except Exception as exc:
            raise BrowserError(f"Snapshot failed: {exc}") from exc
        elements = [
            Element(
                id=el["id"],
                tag=el["tag"],
                role=el["role"],
                name=el["name"],
                type=el["type"],
                value=el["value"],
                href=el["href"],
                disabled=el["disabled"],
                checked=el["checked"],
                in_viewport=el["inViewport"],
                x=el["x"],
                y=el["y"],
                w=el["w"],
                h=el["h"],
            )
            for el in data["elements"]
        ]
        return Snapshot(
            url=data["url"],
            title=data["title"],
            elements=elements,
            text=data.get("text", ""),
            scroll=data.get("scroll", {}),
            viewport=data.get("viewport", {}),
            iframe_count=data.get("iframeCount", 0),
            dialog=self._dialog,
            open_tabs=len(self.pages()),
        )

    def pages(self) -> list:
        """Open, non-closed pages (the first one is the active tab)."""
        if self._context is None:
            return []
        return [p for p in self._context.pages if not p.is_closed()]

    async def switch_tab(self, index: int) -> None:
        pages = self.pages()
        if index < 0 or index >= len(pages):
            raise BrowserError(f"Tab {index} does not exist (open: {len(pages)})")
        self._page = pages[index]
        await self._page.bring_to_front()
        self._humanizer = build_humanizer(
            self._page, use_os_input=self.config.use_os_input, enabled=self.config.humanize
        )

    async def close_tab(self, index: int) -> None:
        pages = self.pages()
        if len(pages) <= 1:
            raise BrowserError("Cannot close the last tab")
        await pages[index].close()
        self._page = self.pages()[0]

    # ------------------------------------------------------------------ actions
    def _locator(self, element_id: int):
        return self.page.locator(f'[data-hba-id="{element_id}"]').first

    async def _aim(self, element_id: int) -> None:
        """Move the pointer along a curve to the element centre."""
        locator = self._locator(element_id)
        try:
            await locator.scroll_into_view_if_needed(timeout=3000)
            box = await locator.bounding_box()
            if box:
                await self.humanizer.move_to(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        except Exception as exc:
            system_logger.debug("Could not aim at [%s]: %s", element_id, exc)

    async def click(self, element_id: int, button: str = "left") -> None:
        locator = self._locator(element_id)
        await self._aim(element_id)
        try:
            await locator.click(button=button, timeout=self.config.action_timeout_ms)
        except Exception as exc:
            raise BrowserError(f"Click on [{element_id}] failed: {exc}") from exc
        await self._settle(1200)

    async def fill(self, element_id: int, text: str, submit: bool = False, clear: bool = True) -> None:
        locator = self._locator(element_id)
        await self._aim(element_id)
        try:
            await locator.click(timeout=self.config.action_timeout_ms)
            if clear:
                await locator.fill("", timeout=self.config.action_timeout_ms)
            if text:
                await self.humanizer.type_text(text)
            if submit:
                await self.page.keyboard.press("Enter")
        except Exception as exc:
            raise BrowserError(f"Typing into [{element_id}] failed: {exc}") from exc
        await self._settle(800)

    async def press(self, key: str) -> None:
        await self.page.keyboard.press(key)
        await self._settle(600)

    async def hover(self, element_id: int) -> None:
        await self._aim(element_id)

    async def select_option(self, element_id: int, value: str) -> None:
        locator = self._locator(element_id)
        try:
            await locator.select_option(value)
        except Exception:
            try:
                await locator.select_option(label=value)
            except Exception as exc:
                raise BrowserError(f"Could not select {value!r} in [{element_id}]: {exc}") from exc
        await self._settle(500)

    async def scroll(self, dy: int, element_id: int | None = None) -> None:
        if element_id is not None:
            await self._aim(element_id)
        else:
            # Put the pointer in the middle of the viewport first so the wheel
            # scrolls the page rather than a sidebar.
            await self.humanizer.move_to(
                self.config.viewport_width / 2, self.config.viewport_height / 2
            )
        await self.humanizer.scroll(dy)
        await self._settle(500)

    async def upload(self, element_id: int, path: str) -> None:
        await self._locator(element_id).set_input_files(path)
        await self._settle(600)

    async def text_of(self, element_id: int | None = None) -> str:
        if element_id is None:
            return await self.page.inner_text("body")
        return await self._locator(element_id).inner_text()

    async def evaluate(self, script: str) -> Any:
        return await self.page.evaluate(script)

    async def wait(self, seconds: float) -> None:
        await self.page.wait_for_timeout(int(seconds * 1000))

    async def wait_for_selector(self, selector: str, timeout_ms: int | None = None) -> None:
        await self.page.wait_for_selector(selector, timeout=timeout_ms or self.config.action_timeout_ms)

    async def screenshot(self, path: Path | str | None = None, full_page: bool = False) -> Path:
        if path is None:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            path = Path(self.config.screenshots_dir) / f"shot_{stamp}.png"
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.page.screenshot(path=str(path), full_page=full_page)
        return path

    async def screenshot_with_marks(self, snapshot: Snapshot, quality: int = 70) -> bytes:
        """Screenshot with numbered boxes matching the element ids.

        A vision model clicks far more accurately when the id it is told about is
        visibly drawn on the element it must click.
        """
        visible = [e for e in snapshot.elements if e.in_viewport][: self.config.max_marks]
        marks = [{"id": e.id, "x": e.x - e.w / 2, "y": e.y - e.h / 2, "w": e.w, "h": e.h} for e in visible]
        try:
            await self.page.evaluate(_MARK_JS, marks)
            return await self.screenshot_bytes(quality=quality)
        finally:
            try:
                await self.page.evaluate(_CLEAR_MARKS_JS)
            except Exception:  # pragma: no cover - page may have navigated
                pass

    async def screenshot_bytes(self, quality: int = 70, full_page: bool = False) -> bytes:
        """JPEG screenshot bytes, sized for a vision model rather than an archive."""
        return await self.page.screenshot(
            type="jpeg", quality=max(10, min(quality, 95)), full_page=full_page
        )

    async def current_url(self) -> str:
        return self.page.url
