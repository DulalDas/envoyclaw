"""GitHub control for the owner's repos. Reads run directly; writes
(creating an issue) need a preview and `apply <id>`, like site edits.

Token: ENVOYCLAW_GITHUB_TOKEN in the environment. Use a fine-grained
token limited to the repos you want: Contents write (commit, revert),
Actions write (deploy), Issues write (issues). Without it every command
says so.

Writes (commit, revert, deploy, issue) are always PREVIEW first: they
stage a change id and run only when he types `apply <id>`; a commit or
revert can be undone with `rollback <id>`. Nothing is inferred from
language and nothing runs from a voice note.

Standard library only.
"""

import base64
import difflib
import hashlib
import json
import os
import posixpath
import re
import urllib.error
import urllib.request

from . import bn

API = "https://api.github.com"
MAX_BYTES = 60000
TEXT_EXT = (".html", ".htm", ".css", ".js", ".json", ".txt", ".xml", ".md",
            ".php", ".svg", ".py", ".yml", ".yaml", ".toml", ".cfg")


def safe_path(path):
    p = posixpath.normpath(path.strip().lstrip("/"))
    if (not p or p == "." or p.startswith("..") or "\x00" in p
            or p.startswith(".git/") or p == ".git"
            or not p.lower().endswith(TEXT_EXT)):
        raise GithubError("এই path চলবে না: %s" % path)
    return p


def clean_model_file(reply):
    reply = reply.strip()
    m = re.match(r"^```[a-zA-Z0-9]*\n(.*)\n```$", reply, re.DOTALL)
    return m.group(1) if m else reply


REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class GithubError(IOError):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


class Github:
    def __init__(self, owner, env=None, http=None):
        self.owner = owner
        self.env = os.environ if env is None else env
        self.http = http or self._http

    def _token(self):
        t = self.env.get("ENVOYCLAW_GITHUB_TOKEN", "")
        if not t:
            raise GithubError("GitHub যুক্ত করা নেই (ENVOYCLAW_GITHUB_TOKEN সেট করো)")
        return t

    def _http(self, method, path, body=None):
        req = urllib.request.Request(
            API + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + self._token(),
                     "Accept": "application/vnd.github+json",
                     "User-Agent": "EnvoyClaw",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode() or "null")
        except urllib.error.HTTPError as e:
            raise GithubError("GitHub HTTP %d ফিরিয়েছে" % e.code, e.code)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise GithubError("GitHub-এ কল হয়নি: %s" % type(e).__name__)

    def repo(self, name):
        name = name.strip()
        if "/" not in name:
            name = "%s/%s" % (self.owner, name)
        if not REPO_RE.match(name):
            raise GithubError("repo-র নাম ঠিক নেই")
        return name

    # reads
    def repos(self):
        data = self.http("GET", "/user/repos?per_page=30&sort=pushed")
        return bn.repos_title() + "\n" + "\n".join(
            bn.repo_line(r["full_name"], r.get("private")) for r in data)

    def issues(self, name):
        r = self.repo(name)
        data = [i for i in self.http(
            "GET", "/repos/%s/issues?state=open&per_page=15" % r)
            if "pull_request" not in i]
        return (bn.repo_issues_title(r) + "\n" + "\n".join(
            "#%d %s" % (i["number"], i["title"][:80]) for i in data)
            if data else bn.repo_no_issues(r))

    def prs(self, name):
        r = self.repo(name)
        data = self.http("GET", "/repos/%s/pulls?state=open&per_page=15" % r)
        return (bn.repo_prs_title(r) + "\n" + "\n".join(
            "#%d %s" % (p["number"], p["title"][:80]) for p in data)
            if data else bn.repo_no_prs(r))

    def commits(self, name, n=5):
        """The last few commits, short sha and first line, in Bengali."""
        r = self.repo(name)
        data = self.http("GET", "/repos/%s/commits?per_page=%d" % (r, n))
        if not data:
            return bn.repo_no_commits(r)
        lines = [bn.repo_commits_title(r, len(data))]
        for c in data:
            commit = c.get("commit") or {}
            msg = (commit.get("message") or "").splitlines()
            date = ((commit.get("author") or {}).get("date") or "")[:10]
            lines.append(bn.repo_commit_line(c.get("sha", "")[:7],
                                             (msg[0] if msg else "")[:80],
                                             date))
        return "\n".join(lines)

    def ci(self, name):
        r = self.repo(name)
        data = self.http("GET", "/repos/%s/actions/runs?per_page=3" % r)
        runs = data.get("workflow_runs", [])
        return "\n".join("%s %s %s" % (x["head_sha"][:7], x["status"],
                                       x.get("conclusion") or "-")
                         for x in runs) or "কোনো CI run নেই।"

    def create_issue(self, name, title, body):
        r = self.repo(name)
        d = self.http("POST", "/repos/%s/issues" % r,
                      {"title": title, "body": body})
        return "issue #%d খোলা হয়েছে: %s" % (d["number"], d["html_url"])


    # ---- write previews (staged; run only on a typed apply) -----------
    def _info(self, r):
        info = self.http("GET", "/repos/%s" % r)
        return info.get("default_branch") or "main", \
            not info.get("private", False)

    def _split_branch(self, name):
        name, _, branch = name.strip().partition("@")
        return self.repo(name), branch.strip()

    def _get_file(self, r, path, ref):
        """(text, blob_sha) or (None, None) when the file does not exist."""
        try:
            # No ref means the default branch: "?ref=None" is a 404.
            url = "/repos/%s/contents/%s" % (r, path)
            if ref:
                url += "?ref=%s" % ref
            d = self.http("GET", url)
        except GithubError as e:
            if e.code == 404:
                return None, None
            raise
        if isinstance(d, list) or d.get("encoding") != "base64":
            raise GithubError("%s কোনো সাধারণ টেক্সট ফাইল নয়" % path)
        try:
            text = base64.b64decode(d["content"]).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            raise GithubError("%s UTF-8 টেক্সট নয়" % path)
        return text, d["sha"]

    def stage_commit(self, arg, editor):
        m = re.match(r"(\S+)\s+(\S+)\s*::\s*(.+)$", arg, re.DOTALL)
        if not m:
            return "ব্যবহার: gh commit <repo[@branch]> <path> :: <কী বদলাতে হবে>"
        self._token()
        r, branch = self._split_branch(m.group(1))
        path = safe_path(m.group(2))
        if path.startswith(".github/") or "/.github/" in path:
            raise GithubError("workflow ফাইল চ্যাট থেকে বদলানো যায় না")
        instruction = m.group(3).strip()
        default, public = self._info(r)
        branch = branch or default
        old, old_sha = self._get_file(r, path, branch)
        if editor.chain is None:
            raise GithubError("পরিবর্তন লেখার জন্য কোনো মডেল সেট করা নেই")
        if old is not None and len(old.encode()) > MAX_BYTES:
            raise GithubError("ফাইলটা %d বাইটের বেশি; একবারে edit করা যাবে না" % MAX_BYTES)
        new = clean_model_file(editor.chain.chat([{
            "role": "user",
            "content": "Edit the file below as instructed. Reply with the "
                       "COMPLETE new file content only, no commentary, no "
                       "code fences. Change only what the instruction "
                       "needs.\n\nINSTRUCTION: %s\n\nFILE %s:\n%s" % (
                           instruction, path,
                           old if old is not None else "(new file)")}],
            max_tokens=8192))
        if old is not None:
            if old.endswith("\n") and not new.endswith("\n"):
                new += "\n"
            if new == old:
                return "মডেল কোনো পরিবর্তন দেয়নি। কিছুই রাখা হয়নি।"
            if len(new) < len(old) * 0.5:
                raise GithubError("নতুন ফাইলটা আগেরটার অর্ধেকেরও কম, নষ্ট হয়েছে ভেবে থামলাম")
        diff = "\n".join(difflib.unified_diff(
            (old or "").splitlines(), new.splitlines(), "a/" + path,
            "b/" + path, lineterm="", n=2))
        if len(diff) > 2500:
            diff = diff[:2500] + "\n... (diff cut)"
        eid = editor.stage({
            "kind": "gh_commit", "repo": r, "branch": branch, "path": path,
            "old": old, "old_sha": old_sha, "new": new,
            "message": "EnvoyClaw: " + instruction[:70].replace("\n", " ")})
        return ("শুধু PREVIEW, কিছুই commit হয়নি।\nRepo: %s (%s), branch %s\n%s\n\nchange id %s। commit করতে 'apply %s' লিখো%s। পরে ফেরাতে 'rollback %s'।" % (
                    r, "PUBLIC" if public else "private", branch, diff,
                    eid, eid, " (সবাই দেখতে পাবে)" if public else "",
                    eid))

    def stage_revert(self, arg, editor):
        parts = arg.split()
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{7,40}", parts[1]):
            return "ব্যবহার: gh revert <repo> <commit sha>"
        self._token()
        r = self.repo(parts[0])
        default, public = self._info(r)
        c = self.http("GET", "/repos/%s/commits/%s" % (r, parts[1]))
        files = c.get("files") or []
        if not files or len(files) > 5 or len(c.get("parents", [])) != 1:
            raise GithubError("শুধু ১-৫টা ফাইল ছোঁয়া সাধারণ commit ফেরানো যায়")
        parent = c["parents"][0]["sha"]
        plan = []
        for f in files:
            if f.get("status") not in ("added", "modified", "removed"):
                raise GithubError("ওই commit-এ rename বা অদ্ভুত ফাইল আছে; নিজে থেকে ফেরাচ্ছি না")
            path = safe_path(f["filename"])
            head, head_sha = self._get_file(r, path, default)
            if f["status"] == "removed":
                if head is not None:
                    raise GithubError("%s আবার এসে গেছে; হাতে ফেরাও"
                                      % path)
                before, _ = self._get_file(r, path, parent)
                plan.append({"path": path, "action": "restore",
                             "text": before})
                continue
            if head_sha != f.get("sha"):
                raise GithubError("%s ওই commit-এর পরে বদলেছে; হাতে ফেরাও" % path)
            if f["status"] == "added":
                plan.append({"path": path, "action": "delete",
                             "head_sha": head_sha})
            else:
                before, _ = self._get_file(r, path, parent)
                plan.append({"path": path, "action": "restore",
                             "text": before, "head_sha": head_sha})
        eid = editor.stage({
            "kind": "gh_revert", "repo": r, "branch": default,
            "target": parts[1], "plan": plan,
            "message": "EnvoyClaw: revert %s" % parts[1][:7]})
        return ("শুধু PREVIEW, কিছু বদলায়নি।\n%s ফেরাব %s (%s)-এ, branch %s:\n%s\n\nchange id %s। করতে 'apply %s' লিখো।" % (parts[1][:7], r, "PUBLIC" if public else "private",
                         default, "\n".join("- %s %s" % (p["action"],
                                                        p["path"])
                                            for p in plan), eid, eid))

    def stage_deploy(self, arg, editor):
        parts = arg.split()
        if not parts:
            return "ব্যবহার: gh deploy <repo> [workflow.yml] [branch]"
        self._token()
        r = self.repo(parts[0])
        default, public = self._info(r)
        wf = parts[1] if len(parts) > 1 else None
        ref = parts[2] if len(parts) > 2 else default
        if wf is None:
            flows = self.http("GET", "/repos/%s/actions/workflows" % r
                              ).get("workflows", [])
            pick = [w for w in flows if "deploy" in (
                w.get("path", "") + w.get("name", "")).lower()] or flows
            if not pick:
                return "%s-এ কোনো workflow নেই, deploy করার কিছু নেই।" % r
            wf = os.path.basename(pick[0]["path"])
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.ya?ml", wf) \
                or not re.fullmatch(r"[A-Za-z0-9_./-]+", ref):
            raise GithubError("workflow বা branch-এর নাম ঠিক নেই")
        eid = editor.stage({"kind": "gh_deploy", "repo": r, "workflow": wf,
                            "ref": ref})
        return ("শুধু PREVIEW, কিছু শুরু হয়নি।\n%s-এর %s-এ workflow %s চালাব (%s)। default branch-এ push হলে CI সবুজ হলেই deploy হয়ে যায়।\n\nchange id %s। শুরু করতে 'apply %s' লিখো।" % (
                    wf, ref, r, "PUBLIC" if public else "private", eid, eid))

    # ---- executors, called by Editor.apply / Editor.rollback ----------
    def _put(self, r, path, text, branch, message, sha):
        body = {"message": message, "branch": branch,
                "content": base64.b64encode(text.encode()).decode()}
        if sha:
            body["sha"] = sha
        return self.http("PUT", "/repos/%s/contents/%s" % (r, path), body)

    def _delete(self, r, path, branch, message, sha):
        return self.http("DELETE", "/repos/%s/contents/%s" % (r, path), {
            "message": message, "branch": branch, "sha": sha})

    def exec_commit(self, rec):
        r, path, branch = rec["repo"], rec["path"], rec["branch"]
        live, sha = self._get_file(r, path, branch)
        if sha != rec["old_sha"]:
            raise GithubError("preview-এর পর %s GitHub-এ বদলেছে; নতুন preview বানাও" % path)
        d = self._put(r, path, rec["new"], branch, rec["message"], sha)
        rec["commit"] = d["commit"]["sha"]
        rec["new_sha"] = d["content"]["sha"]
        return "%s commit হয়েছে %s %s-এ: %s। 'rollback %s' দিলে ফিরে যাবে।" % (
            d["commit"]["sha"][:7], r, branch,
            d["commit"].get("html_url", ""), rec["id"])

    def undo_commit(self, rec):
        r, path, branch = rec["repo"], rec["path"], rec["branch"]
        live, sha = self._get_file(r, path, branch)
        if sha != rec.get("new_sha"):
            raise GithubError("এই commit-এর পর %s আবার বদলেছে; নতুন কাজের উপর দিয়ে ফেরাচ্ছি না" % path)
        msg = "EnvoyClaw: rollback %s" % rec["id"]
        if rec["old"] is None:
            d = self._delete(r, path, branch, msg, sha)
        else:
            d = self._put(r, path, rec["old"], branch, msg, sha)
        return "ফিরিয়ে নিলাম: %s আগের মতোই আছে (commit %s)।" % (
            path, d["commit"]["sha"][:7])

    def exec_revert(self, rec):
        r, branch = rec["repo"], rec["branch"]
        done = []
        for p in rec["plan"]:
            live, sha = self._get_file(r, p["path"], branch)
            if sha != p.get("head_sha"):
                raise GithubError("preview-এর পর %s বদলেছে; নতুন preview বানাও (%d টা ফাইল আগেই ফেরানো হয়েছে)" % (p["path"], len(done)))
            if p["action"] == "delete":
                d = self._delete(r, p["path"], branch, rec["message"], sha)
            else:
                d = self._put(r, p["path"], p["text"], branch,
                              rec["message"], sha)
            done.append(d["commit"]["sha"][:7])
        return "%s ফেরানো হয়েছে %s-এ: commit %s।" % (
            rec["target"][:7], r, ", ".join(done))

    def exec_deploy(self, rec):
        try:
            self.http("POST", "/repos/%s/actions/workflows/%s/dispatches" % (
                rec["repo"], rec["workflow"]), {"ref": rec["ref"]})
        except GithubError as e:
            if e.code == 422:
                raise GithubError("ওই workflow হাতে চালানো যায় না (workflow_dispatch নেই); main-এ push হলে CI দিয়ে deploy হবে")
            raise
        return "%s শুরু হয়েছে %s-এ। দেখতে: gh ci %s" % (
            rec["workflow"], rec["ref"], rec["repo"])

    def attach(self, editor):
        """Register the executors on the editor (idempotent)."""
        editor.executors["gh_issue"] = lambda r: self.create_issue(
            r["repo"], r["title"], r["body"])
        editor.executors["gh_commit"] = self.exec_commit
        editor.executors["gh_revert"] = self.exec_revert
        editor.executors["gh_deploy"] = self.exec_deploy
        editor.rollbackers["gh_commit"] = self.undo_commit
        editor.rollbackers["gh_revert"] = None  # revert again instead

    def handle(self, arg, editor):
        parts = arg.split(None, 1)
        sub = parts[0].lower() if parts else "repos"
        rest = parts[1] if len(parts) > 1 else ""
        if sub == "repos":
            return self.repos()
        if sub == "commits":
            return self.commits(rest.split()[0] if rest else "")
        if sub in ("issues", "prs", "ci") and rest:
            return getattr(self, sub)(rest.split()[0])
        if sub == "commit":
            return self.stage_commit(rest, editor)
        if sub == "revert":
            return self.stage_revert(rest, editor)
        if sub == "deploy":
            return self.stage_deploy(rest, editor)
        if sub == "issue" and "::" in rest:
            repo, _, tb = rest.partition("::")
            title, _, body = tb.partition("|")
            self._token()
            r = self.repo(repo)
            eid = editor.stage({"kind": "gh_issue", "repo": r,
                                "title": title.strip()[:200],
                                "body": body.strip()[:4000]})
            return ("শুধু PREVIEW, কিছু খোলা হয়নি।\nRepo: %s\nশিরোনাম: %s\nবর্ণনা: %s\n\nchange id %s। খুলতে 'apply %s' লিখো।" % (r, title.strip()[:200], body.strip()[:300],
                             eid, eid, ))
        return ("ব্যবহার: gh repos | gh commits <repo> | gh issues <repo> | gh prs <repo> | gh ci <repo> | gh issue <repo> :: <title> | <body> | gh commit <repo> <path> :: <change> | gh revert <repo> <sha> | gh deploy <repo> [workflow] [branch]")
