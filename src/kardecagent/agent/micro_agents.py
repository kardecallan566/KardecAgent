"""Split a larger plan into one small agent per file, run in order with fresh context."""
from __future__ import annotations

import os
import re
from pathlib import Path

from ..tasks import Subtask, TaskBoard

_PATH = re.compile(r"(?<![\w./\\-])((?:[\w-]+/)*[\w-]+\.(?:py|jsx?|tsx?|rs|go|java|cs|html|css|json|toml|md|sql))(?!\w)")
MAX_AGENTS = 6


def plan_files(plan) -> list[str]:
    """Files named by the plan, in the order the plan mentions them."""
    impact = plan.impact_analysis if isinstance(plan.impact_analysis, dict) else {}
    found: list[str] = []
    for text in [*plan.steps, *impact.get("planned_paths", [])]:
        for match in _PATH.findall(str(text).replace("\\", "/")):
            if not any(match == item or item.endswith("/" + match) for item in found):
                found.append(match)
    return found


def is_small_model(llm) -> bool:
    name = str(getattr(llm, "model", "") or "").lower()
    match = re.search(r"(?<![\d.])e?(\d+(?:\.\d+)?)b\b", name)
    if match:
        return float(match[1]) <= 7
    # LFM tags such as "lfm3:latest" carry no size; the family is small.
    return name.rsplit("/", 1)[-1].startswith("lfm")


def should_use_micro_agents(llm, plan) -> bool:
    mode = os.getenv("KARDECAGENT_MICRO_AGENTS", "auto").strip().lower()
    if mode in {"0", "false", "no"} or not 2 <= len(plan_files(plan)) <= 18:
        return False
    return mode in {"1", "always"} or is_small_model(llm)


def micro_board(plan) -> TaskBoard:
    files = plan_files(plan)
    size = -(-len(files) // MAX_AGENTS)
    groups = [files[i:i + size] for i in range(0, len(files), size)]
    steps = tuple(range(1, len(plan.steps) + 1))
    board, done, previous = TaskBoard(), [], None
    for index, group in enumerate(groups, 1):
        names = ", ".join(group)
        related = [step for step in plan.steps if any(Path(name).name in step for name in group)]
        instruction = (
            f"Faça SOMENTE a parte de {names}. Pedido geral: {plan.summary}. "
            + ("Passos do plano para estes arquivos: " + " ".join(related) if related else "")
        )
        sid = f"micro_{index}"
        board.add(Subtask(
            id=sid, title=f"Agente {index}: {names}", objective=instruction,
            # Earlier files stay in scope so this agent can read what it depends on.
            scope=tuple([*group, *done, *[name for name in files if name not in group and name not in done]]), dependencies=(previous,) if previous else (),
            completion_criteria=(f"A parte de {names} foi implementada e relida.",),
            plan_steps=steps, execution_steps=(instruction,), depth=0,
        ))
        done += group
        previous = sid
    return board
