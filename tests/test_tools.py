"""Tool executor tests against the local site."""

import pytest

from hba.browser import BrowserSession
from hba.config import MemoryConfig, SafetyConfig
from hba.memory import Memory
from hba.safety import SafetyGuard
from hba.skills import SkillRegistry
from hba.tools import TOOL_SCHEMAS, ToolExecutor


@pytest.fixture
async def executor(browser_config, tmp_path, site_url):
    browser = BrowserSession(browser_config)
    await browser.start()
    await browser.goto(site_url)
    memory = Memory(MemoryConfig(db_path=tmp_path / "m.db"))
    skills = SkillRegistry(tmp_path / "skills", memory)
    safety = SafetyGuard(SafetyConfig(block_private_networks=False, confirm_tools=["run_js"]))
    ex = ToolExecutor(browser, memory, skills, safety, memory.create_task("test"))
    ex.snapshot = await browser.snapshot()
    yield ex
    await browser.close()
    memory.close()


def find(snapshot, needle):
    for element in snapshot.elements:
        if needle.lower() in element.name.lower():
            return element
    raise AssertionError(f"{needle} not in snapshot")


def test_schemas_cover_every_handler(executor):
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert names == set(executor._handlers), "schema/handler drift"


@pytest.mark.asyncio
async def test_click_reports_element(executor):
    obs = await executor.execute("click", {"element_id": find(executor.snapshot, "Products table").id})
    assert obs.ok and "Clicked" in obs.text


@pytest.mark.asyncio
async def test_unknown_element_fails_cleanly(executor):
    obs = await executor.execute("click", {"element_id": 999})
    assert not obs.ok
    assert "not in the current snapshot" in obs.text


@pytest.mark.asyncio
async def test_unknown_tool_fails_cleanly(executor):
    obs = await executor.execute("teleport", {})
    assert not obs.ok and "Unknown tool" in obs.text


@pytest.mark.asyncio
async def test_upload_requires_existing_file(executor):
    obs = await executor.execute("upload_file", {"element_id": 0, "path": "/nope.txt"})
    assert not obs.ok and "File not found" in obs.text


@pytest.mark.asyncio
async def test_upload_attaches_file(executor, tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("hello")
    obs = await executor.execute(
        "upload_file", {"element_id": find(executor.snapshot, "Upload document").id, "path": str(target)}
    )
    assert obs.ok, obs.text
    assert await executor.browser.evaluate("document.getElementById('doc').files[0].name") == "doc.txt"


@pytest.mark.asyncio
async def test_run_js_is_denied_without_confirmation(executor):
    obs = await executor.execute("run_js", {"script": "1+1"})
    assert not obs.ok and "confirmation" in obs.text


@pytest.mark.asyncio
async def test_run_js_runs_when_confirmed(executor):
    async def allow(tool, args):
        return True

    executor.safety._confirm = allow
    obs = await executor.execute("run_js", {"script": "1+1"})
    assert obs.ok and obs.data["result"] == 2


@pytest.mark.asyncio
async def test_password_is_redacted_in_observation(executor):
    element = find(executor.snapshot, "Password")
    obs = await executor.execute("type_text", {"element_id": element.id, "text": "hunter2"})
    assert obs.ok
    assert "hunter2" not in obs.text and "***" in obs.text


@pytest.mark.asyncio
async def test_remember_and_recall_round_trip(executor):
    await executor.execute("remember", {"content": "Plan costs $29", "tags": "pricing"})
    obs = await executor.execute("recall", {"query": "plan pricing"})
    assert obs.ok and "Plan costs $29" in obs.text
