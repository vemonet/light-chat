"""Agent Skills (https://agentskills.io) of the agent: instructions for a task, read by the model only when it needs them.

Each skill is a folder of `skills/` with a `SKILL.md`: a YAML frontmatter with its `name` and `description`, listed in
the system prompt, followed by the instructions returned by the `load_skill` tool. A skill with `always: true` in the
`metadata` of its frontmatter has its instructions written in the system prompt instead, applied to every request.
"""

from pathlib import Path
from typing import NamedTuple

import yaml

SKILLS_DIR = Path(__file__).parent / "skills"


class Skill(NamedTuple):
    name: str
    description: str
    """When to use the skill, the only part the model sees before loading it"""
    instructions: str
    always: bool = False
    """Instructions written in the system prompt, instead of read with `load_skill` when a request matches"""


def read_skills(folder: Path = SKILLS_DIR) -> dict[str, Skill]:
    """Skills of a folder by name, from the `SKILL.md` of each of its subfolders"""
    skills = {}
    for file in sorted(folder.glob("*/SKILL.md")):
        # Frontmatter between the first two `---` lines, instructions after
        _, frontmatter, instructions = file.read_text(encoding="utf-8").split("---\n", 2)
        meta = yaml.safe_load(frontmatter)
        always = bool((meta.get("metadata") or {}).get("always"))
        skills[meta["name"]] = Skill(meta["name"], " ".join(meta["description"].split()), instructions.strip(), always)
    return skills


SKILLS = read_skills()

# Section of the system prompt for the skills: the instructions of the ones always loaded, then the list of the others
SKILLS_PROMPT = "\n\n".join(
    [
        *(s.instructions for s in SKILLS.values() if s.always),
        "# Skills\n\nInstructions for specific tasks. When a request matches one of these skills, call `load_skill` "
        "with its name before answering, and follow the instructions it returns.\n\n"
        + "\n".join(f"- `{s.name}`: {s.description}" for s in SKILLS.values() if not s.always),
    ]
)
