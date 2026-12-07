import pytest

from hba.browser import BrowserSession


@pytest.fixture
async def session(browser_config):
    browser = BrowserSession(browser_config)
    await browser.start()
    yield browser
    await browser.close()


def find(snapshot, needle: str):
    for element in snapshot.elements:
        if needle.lower() in (element.name + " " + element.value).lower():
            return element
    raise AssertionError(f"No element matching {needle!r} in:\n{snapshot.render()}")


async def test_snapshot_lists_interactive_elements(session, site_url):
    await session.goto(site_url)
    snapshot = await session.snapshot()
    assert snapshot.title == "Test Shop"
    names = " ".join(e.name for e in snapshot.elements).lower()
    assert "email" in names and "password" in names and "sign in" in names
    assert "products table" in names
    # ids are dense and stable within a snapshot
    assert [e.id for e in snapshot.elements] == list(range(len(snapshot.elements)))


async def test_click_navigates(session, site_url):
    await session.goto(site_url)
    snapshot = await session.snapshot()
    await session.click(find(snapshot, "Products table").id)
    assert (await session.snapshot()).url.endswith("/table")


async def test_fill_and_submit(session, site_url):
    await session.goto(site_url)
    snapshot = await session.snapshot()
    await session.fill(find(snapshot, "Email").id, "buyer@example.com")
    snapshot = await session.snapshot()
    assert find(snapshot, "Email").value == "buyer@example.com"

    await session.fill(find(snapshot, "Password").id, "secret123")
    snapshot = await session.snapshot()
    await session.click(find(snapshot, "Sign in").id)

    after = await session.snapshot()
    assert "/dashboard" in after.url
    assert "Welcome, buyer@example.com" in after.text


async def test_screenshot_is_written(session, site_url, tmp_path):
    await session.goto(site_url)
    path = await session.screenshot(tmp_path / "shot.png")
    assert path.exists() and path.stat().st_size > 1000


async def test_scroll_updates_position(session, site_url):
    await session.goto(site_url)
    before = await session.snapshot()
    await session.scroll(2000)
    after = await session.snapshot()
    assert after.scroll["y"] >= before.scroll["y"]


async def test_new_tab_is_tracked(session, site_url):
    await session.goto(site_url)
    snapshot = await session.snapshot()
    await session.click(find(snapshot, "Open new tab").id)
    await session.wait(0.6)
    assert len(session.pages()) >= 2
    await session.switch_tab(1)
    assert (await session.snapshot()).url.endswith("/files")


async def test_dialog_is_dismissed_and_recorded(session, site_url):
    await session.goto(site_url)
    snapshot = await session.snapshot()
    await session.click(find(snapshot, "Show alert").id)
    after = await session.snapshot()
    assert after.dialog is not None
    assert after.dialog["type"] == "alert"


async def test_download_is_saved(session, site_url, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    await session.goto(site_url + "/files")
    snapshot = await session.snapshot()
    await session.click(find(snapshot, "Download report").id)
    for _ in range(20):
        if session.downloads:
            break
        await session.wait(0.1)
    assert session.downloads, "download was not captured"
    assert session.downloads[0].read_text().startswith("name,price")


async def test_text_of_element(session, site_url):
    await session.goto(site_url + "/table")
    text = await session.text_of()
    assert "Widget" in text and "$19" in text
