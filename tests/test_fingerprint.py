"""Regression tests for the stealth layer.

The previous implementation threw "Illegal invocation" on load, which disabled
every protection and left a page error behind. These tests fail if that
returns, and they assert that the patches actually take effect.
"""

import pytest

from hba.browser import BrowserSession


@pytest.fixture
async def page(browser_config):
    browser = BrowserSession(browser_config)
    await browser.start()
    await browser.page.goto("data:text/html,<h1>fingerprint</h1>")
    yield browser.page
    await browser.close()


async def test_no_page_errors_from_the_injected_script(page):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    await page.reload()
    await page.wait_for_timeout(200)
    assert errors == []


async def test_webdriver_flag_is_hidden(page):
    assert await page.evaluate("navigator.webdriver") in (None, False)


async def test_webgl_vendor_is_spoofed(page):
    vendor = await page.evaluate(
        """() => {
            const gl = document.createElement('canvas').getContext('webgl');
            if (!gl) return 'no-webgl';
            const ext = gl.getExtension('WEBGL_debug_renderer_info');
            return ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : 'no-ext';
        }"""
    )
    if vendor == "no-webgl":
        pytest.skip("headless environment has no WebGL")
    assert vendor == "Intel Inc."


async def test_canvas_reads_are_noised_but_stable(page):
    result = await page.evaluate(
        """() => {
            const c = document.createElement('canvas'); c.width = 40; c.height = 40;
            const ctx = c.getContext('2d');
            ctx.fillStyle = '#123456'; ctx.fillRect(0, 0, 40, 40);
            const a = Array.from(ctx.getImageData(0, 0, 40, 40).data.slice(0, 400));
            const b = Array.from(ctx.getImageData(0, 0, 40, 40).data.slice(0, 400));
            let deviating = 0;
            for (let i = 0; i < a.length; i += 4) {
              if (a[i] !== 0x12 || a[i + 1] !== 0x34 || a[i + 2] !== 0x56) deviating++;
            }
            return {same: JSON.stringify(a) === JSON.stringify(b), deviating: deviating};
        }"""
    )
    assert result["same"], "repeated reads must be stable, not random per call"
    # The fill colour is #123456; at least one pixel must have been shifted.
    assert result["deviating"] > 0, "canvas output was not noised at all"


async def test_layout_properties_are_not_corrupted(page):
    """The old script jittered offsetWidth, which visibly broke page layout."""
    widths = await page.evaluate(
        """() => {
            const d = document.createElement('div');
            d.style.fontFamily = 'serif'; d.textContent = 'measure me';
            document.body.appendChild(d);
            const w = [];
            for (let i = 0; i < 5; i++) w.push(d.offsetWidth);
            return w;
        }"""
    )
    assert len(set(widths)) == 1
