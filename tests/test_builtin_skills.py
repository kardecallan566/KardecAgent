from pathlib import Path

import pytest

from kardecagent.agent.loop import AgentLoop
from kardecagent.agent.skill_orchestrator import SkillOrchestrator
from kardecagent.agent.skills import SkillCatalog


def test_every_builtin_skill_loads(tmp_path: Path):
    catalog = SkillCatalog(tmp_path)
    builtin = [item for item in catalog.discover() if item.source == "builtin"]
    assert len(builtin) == 72
    folder = Path(__import__("kardecagent").__file__).parent / "native_skills"
    for item in builtin:
        assert "## " in (folder / item.id / "SKILL.md").read_text(encoding="utf-8")
        assert set(item.dependencies) <= {other.id for other in builtin}


@pytest.mark.parametrize("task, expected", [
    ("crie uma tela em flutter", "flutter-development"),
    ("corrija o erro no login do react", "authentication-flows"),
    ("escreva uma consulta sql no sqlite", "sql-queries"),
    ("crie um Dockerfile para o projeto", "docker-containers"),
    ("melhore a acessibilidade da pagina", "web-accessibility"),
])
def test_requests_pick_a_specific_skill(tmp_path: Path, task: str, expected: str):
    assert expected in SkillOrchestrator(SkillCatalog(tmp_path)).select(task).candidate_ids


def test_planning_context_carries_only_matching_skills(tmp_path: Path):
    listed = AgentLoop._available_skills(tmp_path, "crie uma tela em flutter")
    assert 0 < len(listed) <= 5
    assert AgentLoop._available_skills(tmp_path, "oi") == []
