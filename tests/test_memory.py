from pathlib import Path

from hba.config import MemoryConfig
from hba.memory import Memory


def make_memory(tmp_path: Path) -> Memory:
    return Memory(MemoryConfig(db_path=tmp_path / "m.db"))


def test_task_lifecycle(tmp_path):
    memory = make_memory(tmp_path)
    task_id = memory.create_task("find prices", "https://example.com")
    task = memory.get_task(task_id)
    assert task["goal"] == "find prices"
    assert task["status"] == "running"

    memory.update_task(task_id, status="completed", summary="found 3")
    assert memory.get_task(task_id)["status"] == "completed"
    assert memory.latest_unfinished_task() is None
    memory.close()


def test_steps_are_ordered_and_parsed(tmp_path):
    memory = make_memory(tmp_path)
    task_id = memory.create_task("t")
    for i in range(3):
        memory.add_step(task_id, i + 1, "click", {"element_id": i}, f"obs {i}", ok=True)
    steps = memory.get_steps(task_id)
    assert [s["idx"] for s in steps] == [1, 2, 3]
    assert steps[0]["args"] == {"element_id": 0}
    memory.close()


def test_fact_search(tmp_path):
    memory = make_memory(tmp_path)
    memory.remember("The Pro plan costs $29 per month", tags=["pricing"])
    memory.remember("Support email is help@example.com")
    hits = memory.search_facts("pricing plan")
    assert hits and "29" in hits[0]["content"]
    assert memory.search_facts("") == []
    memory.close()


def test_memory_persists_across_connections(tmp_path):
    path = tmp_path / "persist.db"
    first = Memory(MemoryConfig(db_path=path))
    task_id = first.create_task("remember me")
    first.remember("a durable fact about widgets", task_id=task_id)
    first.close()

    second = Memory(MemoryConfig(db_path=path))
    assert second.get_task(task_id)["goal"] == "remember me"
    assert second.search_facts("widgets")
    second.close()


def test_skill_upsert_and_search(tmp_path):
    memory = make_memory(tmp_path)
    memory.save_skill("checkout", "Complete a checkout flow", "cart page visible", ["a", "b"])
    memory.save_skill("checkout", "Complete a checkout flow safely", "cart page", ["a", "b", "c"])
    skill = memory.get_skill("checkout")
    assert len(skill["steps"]) == 3
    assert memory.search_skills("checkout flow")[0]["name"] == "checkout"
    memory.record_skill_use("checkout")
    assert memory.get_skill("checkout")["uses"] == 1
    memory.close()


def test_stats(tmp_path):
    memory = make_memory(tmp_path)
    memory.create_task("x")
    stats = memory.stats()
    assert stats["tasks"] == 1
    memory.close()
