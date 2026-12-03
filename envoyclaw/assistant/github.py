"""GitHub control for the owner's repos. Reads run directly; writes
(creating an issue) need a preview and `apply <id>`, like site edits.

Token: ENVOYCLAW_GITHUB_TOKEN in the environment. Use a fine-grained
token limited to the repos you want, read access plus Issues write only
if you want issue creation. Without it every command says so.

Standard library only.
"""

import json
import os
import re
import urllib.error
import urllib.request

API = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class GithubError(IOError):
    pass


class Github:
    def __init__(self, owner, env=None, http=None):
        self.owner = owner
        self.env = os.environ if env is None else env
        self.http = http or self._http

    def _token(self):
        t = self.env.get("ENVOYCLAW_GITHUB_TOKEN", "")
        if not t:
            raise GithubError("GitHub is not connected (set "
                              "ENVOYCLAW_GITHUB_TOKEN)")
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
            raise GithubError("GitHub returned HTTP %d" % e.code)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise GithubError("GitHub call failed: %s" % type(e).__name__)

    def repo(self, name):
        name = name.strip()
        if "/" not in name:
            name = "%s/%s" % (self.owner, name)
        if not REPO_RE.match(name):
            raise GithubError("not a valid repo name")
        return name

    # reads
    def repos(self):
        data = self.http("GET", "/user/repos?per_page=30&sort=pushed")
        return "Repos:\n" + "\n".join(
            "- %s%s" % (r["full_name"], " (private)" if r.get("private")
                        else "") for r in data)

    def issues(self, name):
        r = self.repo(name)
        data = [i for i in self.http(
            "GET", "/repos/%s/issues?state=open&per_page=15" % r)
            if "pull_request" not in i]
        return ("Open issues in %s:\n" % r + "\n".join(
            "#%d %s" % (i["number"], i["title"][:80]) for i in data)
            if data else "No open issues in %s." % r)

    def prs(self, name):
        r = self.repo(name)
        data = self.http("GET", "/repos/%s/pulls?state=open&per_page=15" % r)
        return ("Open PRs in %s:\n" % r + "\n".join(
            "#%d %s" % (p["number"], p["title"][:80]) for p in data)
            if data else "No open PRs in %s." % r)

    def ci(self, name):
        r = self.repo(name)
        data = self.http("GET", "/repos/%s/actions/runs?per_page=3" % r)
        runs = data.get("workflow_runs", [])
        return "\n".join("%s %s %s" % (x["head_sha"][:7], x["status"],
                                       x.get("conclusion") or "-")
                         for x in runs) or "No CI runs."

    def create_issue(self, name, title, body):
        r = self.repo(name)
        d = self.http("POST", "/repos/%s/issues" % r,
                      {"title": title, "body": body})
        return "Created issue #%d: %s" % (d["number"], d["html_url"])

    def handle(self, arg, editor):
        parts = arg.split(None, 1)
        sub = parts[0].lower() if parts else "repos"
        rest = parts[1] if len(parts) > 1 else ""
        if sub == "repos":
            return self.repos()
        if sub in ("issues", "prs", "ci") and rest:
            return getattr(self, sub)(rest.split()[0])
        if sub == "issue" and "::" in rest:
            repo, _, tb = rest.partition("::")
            title, _, body = tb.partition("|")
            self._token()
            r = self.repo(repo)
            eid = editor.stage({"kind": "gh_issue", "repo": r,
                                "title": title.strip()[:200],
                                "body": body.strip()[:4000]})
            return ("PREVIEW only, nothing created.\nRepo: %s\nTitle: %s\n"
                    "Body: %s\n\nChange id %s. Reply 'apply %s' to create "
                    "it." % (r, title.strip()[:200], body.strip()[:300],
                             eid, eid, ))
        return ("Usage: gh repos | gh issues <repo> | gh prs <repo> | "
                "gh ci <repo> | gh issue <repo> :: <title> | <body>")
