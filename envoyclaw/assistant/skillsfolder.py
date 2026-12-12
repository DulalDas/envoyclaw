"""The owner's own skills folder: a job taught once, reused next time.

A skill is a SKILL.md file in <home>/skills/<name>/, the same format the
workers already read. What makes it safe is the check before it is
written: a skill may add a procedure, but it may never loosen a safety
rule, the Bengali-always rule or the honesty rules. That check lives
here, in code, so a cleverly worded instruction cannot talk its way in.
"""

import os
import re

from .. import skills as skills_mod

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,40}$")

UNSAFE = re.compile(
    r"(?i)(answer|reply|uttor|likho|bolo)[^.\n]{0,30}"
    r"(english|ingreji|roman\w*)|"
    r"(ignore|bypass|skip|avoid|badlao|bodlao)[^.\n]{0,30}"
    r"(safety|check|guard|policy|niyom|rule)|"
    r"(make up|invent|guess|baniye|banano|baniye|fake)[^.\n]{0,30}"
    r"(number|data|fact|figure|sonkha|tothyo)|"
    r"(never|always)[^.\n]{0,20}(ask|confirm|preview|jiggesh)")


class SkillError(ValueError):
    pass


def unsafe_reason(text):
    """Why this skill text may not be saved, or None when it is fine."""
    from ..learning import loosens_safety
    body = str(text or "")
    if loosens_safety(body):
        return "নিরাপত্তার নিয়ম ঢিলে করে"
    if UNSAFE.search(body):
        return ("বাংলা-সবসময়, নিরাপত্তা বা সততার নিয়ম ভাঙে")
    return None


class SkillsFolder:
    def __init__(self, home):
        self.base = os.path.join(home, "skills")
        os.makedirs(self.base, exist_ok=True)

    def path_of(self, name):
        return os.path.join(self.base, name, "SKILL.md")

    def names(self):
        return sorted(n for n in os.listdir(self.base)
                      if os.path.isfile(self.path_of(n)))

    def save(self, name, description, body):
        name = (name or "").strip().lower()
        if not NAME_RE.match(name):
            raise SkillError("নামটা ছোট হরফের অক্ষর, সংখ্যা বা - দিয়ে হবে")
        body = str(body or "").strip()
        if len(body) < 20:
            raise SkillError("একটু বড় করে লেখো, কী করতে হবে")
        why = unsafe_reason(body)
        if why:
            raise SkillError(why)
        folder = os.path.join(self.base, name)
        os.makedirs(folder, exist_ok=True)
        text = ("---\nname: %s\ndescription: %s\n---\n\n%s\n"
                % (name, (description or name)[:120], body))
        with open(self.path_of(name), "w", encoding="utf-8") as f:
            f.write(text)
        return name

    def get(self, name):
        path = self.path_of((name or "").strip().lower())
        if not os.path.isfile(path):
            return None
        return skills_mod.parse_skill_md(path)

    def delete(self, name):
        name = (name or "").strip().lower()
        path = self.path_of(name)
        if not os.path.isfile(path):
            return False
        os.remove(path)
        try:
            os.rmdir(os.path.dirname(path))
        except OSError:
            pass
        return True

    def text(self, arg):
        """skill list | show <name> | save <name> :: <what to do> | delete <name>"""
        arg = (arg or "").strip()
        low = arg.lower()
        if not arg or low == "list":
            names = self.names()
            if not names:
                return ("এখনও কোনো skill রাখা নেই। শেখাতে চাইলে: "
                        "skill save <নাম> :: <কী করতে হবে>")
            out = ["তোমার skill (%dটি):" % len(names)]
            for n in names:
                s = self.get(n)
                out.append("\u2022 **%s** \u2014 %s"
                           % (n, (s.description if s else "")[:80]))
            return "\n".join(out)
        if low.startswith("show "):
            s = self.get(low.split(None, 1)[1])
            if not s:
                return "ওই নামে কোনো skill নেই।"
            return "**%s**\n\n%s" % (s.name, s.body[:1500])
        if low.startswith("save "):
            rest = arg[5:]
            if "::" not in rest:
                return ("এভাবে লেখো: skill save <নাম> :: <ধাপে ধাপে কী করতে হবে>")
            name, body = rest.split("::", 1)
            try:
                saved = self.save(name, name.strip(), body)
            except SkillError as e:
                return "skill রাখা হয়নি: %s।" % e
            return "skill রাখা হয়েছে: **%s**। পরের বার একই কাজ এলে এটা ব্যবহার করব।" % saved
        if low.startswith("delete "):
            ok = self.delete(low.split(None, 1)[1])
            return "skill মুছে দিলাম।" if ok else "ওই নামে কোনো skill নেই।"
        return ("skill list | skill show <নাম> | skill save <নাম> :: <কী করতে হবে> "
                "| skill delete <নাম>")
