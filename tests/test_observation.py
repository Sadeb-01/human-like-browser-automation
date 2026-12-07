"""Snapshot diffing, set-of-marks screenshots and network capture."""

from __future__ import annotations

import pytest

from hba.browser import BrowserSession


@pytest.mark.asyncio
async def test_diff_reports_only_changes(agent_config, site_url):
    browser = BrowserSession(agent_config.browser)
    await browser.start()
    try:
        await browser.goto(site_url)
        first = await browser.snapshot()
        full = first.render()
        assert "[0]" in full and "Email" in full

        email = next(e for e in first.elements if e.type == "email")
        await browser.fill(email.id, "buyer@example.com")
        second = await browser.snapshot()
        diff, ratio = second.render_diff(first)
        assert "Changed since last step" in diff
        assert "buyer@example.com" in diff
        assert "Unchanged" in diff
        assert 0 < ratio < 1
        assert len(diff) < len(second.render())
    finally:
        await browser.close()


@pytest.mark.asyncio
async def test_diff_falls_back_after_navigation(agent_config, site_url):
    browser = BrowserSession(agent_config.browser)
    await browser.start()
    try:
        await browser.goto(site_url)
        first = await browser.snapshot()
        await browser.goto(site_url + "/table")
        second = await browser.snapshot()
        _, ratio = second.render_diff(first)
        assert ratio > 0.6
    finally:
        await browser.close()


@pytest.mark.asyncio
async def test_screenshot_with_marks(agent_config, site_url):
    browser = BrowserSession(agent_config.browser)
    await browser.start()
    try:
        await browser.goto(site_url)
        snapshot = await browser.snapshot()
        image = await browser.screenshot_with_marks(snapshot)
        assert image[:2] == b"\xff\xd8"  # JPEG magic
        assert len(image) > 1000
    finally:
        await browser.close()


@pytest.mark.asyncio
async def test_network_capture(agent_config, site_url):
    browser = BrowserSession(agent_config.browser)
    await browser.start()
    try:
        await browser.goto(site_url + "/js")
        button = next(e for e in (await browser.snapshot()).elements if "Load products" in e.name)
        await browser.click(button.id)
        await browser.wait(0.5)
        entries = browser.network_entries(url_contains="api/products")
        assert entries, "the JSON fetch should be captured"
        assert entries[-1].body["products"][0]["name"] == "Widget"
        assert "Widget" in entries[-1].describe()
        browser.clear_network()
        assert browser.network_entries() == []
    finally:
        await browser.close()
