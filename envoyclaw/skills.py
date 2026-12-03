"""Skills: reusable agent knowledge in the open SKILL.md format.

A skill is a directory with a SKILL.md file:

    ---
    name: web-read
    description: Read a web page and extract the useful facts
    ---
    # Web Read
    ...guidance the worker should follow...

The front matter is simple "key: value" lines between --- markers,
so no YAML dependency is needed. Skills ship in the repo's skills/
directory; owners add their own in <home>/skills/. The master injects
matching skill bodies into worker prompts.

The format is intentionally compatible with the SKILL.md conventions
used by other agent tooling, so skills are portable between projects.

Standard library only.
"""

import os


class Skill:
    def __init__(self, name, description, body, path):
        self.name = name
        self.description = description
        self.body = body
        self.path = path


def parse_skill_md(path):
    """Parse one SKILL.md file. Returns a Skill or None if invalid."""
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    name = description = ""
    body = text
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end = i
                break
        if end is not None:
            for line in lines[1:end]:
                if ":" in line:
                    key, _, value = line.partition(":")
                    key = key.strip().lower()
                    if key == "name":
                        name = value.strip()
                    elif key == "description":
                        description = value.strip()
            body = "\n".join(lines[end + 1:]).strip()
    if not name:
        name = os.path.basename(os.path.dirname(path))
    if not body:
        return None
    return Skill(name, description, body, path)


def load_skills(*dirs):
    """Load every SKILL.md under the given directories."""
    skills = []
    for base in dirs:
        if not base or not os.path.isdir(base):
            continue
        for entry in sorted(os.listdir(base)):
            path = os.path.join(base, entry, "SKILL.md")
            if os.path.isfile(path):
                skill = parse_skill_md(path)
                if skill:
                    skills.append(skill)
    return skills


def prompt_section(skills):
    """Render skills as a prompt block for a worker."""
    parts = []
    for s in skills:
        parts.append("## Skill: %s\n%s\n\n%s" % (s.name, s.description,
                                                 s.body))
    return "\n\n".join(parts)
