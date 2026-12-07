from pathlib import Path

from hba.config import MemoryConfig
from hba.memory import Memory
from hba.skills import Skill, SkillRegistry, parse_skill_file

REPO_SKILLS = Path(__file__).resolve().parent.parent / "skills"


def test_builtin_skills_always_available(tmp_path):
    registry = SkillRegistry(tmp_path / "empty")
    names = {s.name for s in registry.all()}
    assert {"login", "fill-form", "extract-table", "download-file"} <= names


def test_parse_frontmatter_file(tmp_path):
    path = tmp_path / "demo.md"
    path.write_text(
        "---\nname: demo\ndescription: Demo skill\nwhen_to_use: always\nsteps:\n  - first\n  - second\n---\n\n# Demo\n"
    )
    skill = parse_skill_file(path)
    assert skill.name == "demo"
    assert skill.steps == ["first", "second"]
    assert skill.when_to_use == "always"


def test_parse_body_steps(tmp_path):
    path = tmp_path / "body.md"
    path.write_text(
        "---\nname: body\ndescription: From body\n---\n\n## Steps\n\n1. one\n2. two\n"
    )
    skill = parse_skill_file(path)
    assert skill.steps == ["one", "two"]


def test_repo_skills_load():
    registry = SkillRegistry(REPO_SKILLS)
    login = registry.get("login")
    assert login is not None
    assert len(login.steps) >= 4
    assert "credentials" in login.render().lower()


def test_search_ranks_by_overlap():
    registry = SkillRegistry(REPO_SKILLS)
    results = registry.search("download a pdf file")
    assert results and results[0].name == "download-file"


def test_save_persists_to_disk_and_memory(tmp_path):
    memory = Memory(MemoryConfig(db_path=tmp_path / "m.db"))
    registry = SkillRegistry(tmp_path / "skills", memory)
    registry.save(
        Skill(name="checkout", description="Complete checkout", when_to_use="cart", steps=["step one"])
    )
    assert (tmp_path / "skills" / "learned" / "checkout.md").exists()
    assert memory.get_skill("checkout")["description"] == "Complete checkout"

    reloaded = SkillRegistry(tmp_path / "skills", memory)
    assert reloaded.get("checkout") is not None
    memory.close()


def test_render_index_lists_every_skill():
    registry = SkillRegistry(REPO_SKILLS)
    index = registry.render_index()
    for skill in registry.all():
        assert skill.name in index
