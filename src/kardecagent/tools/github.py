"""GitHub account access for the agent: create repositories, pull requests and comments.

The token is looked up in KARDECAGENT_GITHUB_TOKEN, then ~/.kardecagent/github_token
(written by the Studio), then `gh auth token`. It is never written into a remote URL.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")
_SECRET_FILE = re.compile(r"(^\.env($|\.(?!example|sample)))|\.(pem|p12|pfx|key)$|^id_(rsa|ed25519)$|^credentials(\.json)?$", re.IGNORECASE)
_IGNORE = [".env", ".env.*", "!.env.example", "*.pem", "*.key", "node_modules/", ".venv/", "venv/",
           "__pycache__/", "dist/", "build/", "target/", ".kardecagent/"]


class GitHubError(RuntimeError):
    pass


def token_path() -> Path:
    return Path.home() / ".kardecagent" / "github_token"


def stored_token() -> str | None:
    value = os.getenv("KARDECAGENT_GITHUB_TOKEN", "").strip()
    if value:
        return value
    try:
        return token_path().read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _token() -> str:
    value = stored_token()
    if not value:
        try:
            done = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
            value = done.stdout.strip() if done.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            value = None
    if not value:
        raise GitHubError("GitHub is not connected. Connect it in the Studio GitHub panel or run `gh auth login`.")
    return value


def git_auth_environment() -> dict[str, str]:
    """Let git authenticate to github.com with the stored token, only through the environment."""
    value = stored_token()
    if not value:
        return {}
    return {
        "KARDECAGENT_PUSH_TOKEN": value, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "credential.https://github.com.helper", "GIT_CONFIG_VALUE_0": "",
        "GIT_CONFIG_KEY_1": "credential.https://github.com.helper",
        "GIT_CONFIG_VALUE_1": '!f() { echo username=x-access-token; echo "password=$KARDECAGENT_PUSH_TOKEN"; }; f',
    }


def _api(method: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {_token()}", "Accept": "application/vnd.github+json",
                 "User-Agent": "KardecAgent"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read())
            message = detail.get("message", "") + " " + json.dumps(detail.get("errors", ""))
        except ValueError:
            message = exc.reason
        raise GitHubError(f"GitHub answered {exc.code}: {message}"[:500]) from exc
    except urllib.error.URLError as exc:
        raise GitHubError(f"Could not reach GitHub: {exc.reason}") from exc


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, env={**os.environ, **git_auth_environment()}, stdin=subprocess.DEVNULL)
    if check and done.returncode != 0:
        raise GitHubError(f"git {args[0]} failed: {done.stderr.strip()[:400]}")
    return done


def repository_slug(root: Path) -> str:
    url = _git(root, "remote", "get-url", "origin").stdout.strip()
    match = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
    if not match:
        raise GitHubError("The origin remote is not a GitHub repository.")
    return f"{match[1]}/{match[2]}"


def status() -> dict:
    return {"connected": True, "login": _api("GET", "/user").get("login")}


def prepare_local_repository(root: Path, name: str, description: str) -> list[str]:
    """git init, .gitignore, README and first commit. Returns the committed files."""
    if not (root / ".git").exists():
        _git(root, "init", "-b", "main")
    ignore = root / ".gitignore"
    current = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    missing = [line for line in _IGNORE if line not in current.splitlines()]
    if missing:
        ignore.write_text((current.rstrip() + "\n" if current.strip() else "") + "\n".join(missing) + "\n", encoding="utf-8")
    readme = root / "README.md"
    if not readme.exists():
        readme.write_text(f"# {name}\n\n{description}\n".rstrip() + "\n", encoding="utf-8")
    _git(root, "add", "-A")
    staged = _git(root, "diff", "--cached", "--name-only").stdout.splitlines()
    secrets = [path for path in staged if _SECRET_FILE.search(Path(path).name)]
    if secrets:
        _git(root, "reset", "-q", check=False)
        raise GitHubError("Refusing to publish files that look like secrets: " + ", ".join(secrets[:5]))
    if staged:
        _git(root, "commit", "-m", "chore: initial commit")
    return staged


def create_repository(root: Path, name: str, description: str = "", private: bool = True) -> dict:
    if not _NAME.fullmatch(name or ""):
        raise GitHubError("Repository name may only contain letters, numbers, dot, dash and underscore.")
    _token()
    if (root / ".git").exists() and _git(root, "remote", "get-url", "origin", check=False).returncode == 0:
        raise GitHubError("This project already has an origin remote; use git_push instead.")
    files = prepare_local_repository(root, name, description)
    created = _api("POST", "/user/repos", {"name": name, "description": description[:300], "private": private})
    _git(root, "remote", "add", "origin", created["clone_url"])
    _git(root, "push", "-u", "origin", "HEAD")
    return {"url": created.get("html_url"), "private": private, "files": len(files)}


def create_pull_request(root: Path, title: str, body: str = "", base: str | None = None,
                        head: str | None = None, draft: bool = False) -> dict:
    slug = repository_slug(root)
    head = head or _git(root, "branch", "--show-current").stdout.strip()
    base = base or _api("GET", f"/repos/{slug}").get("default_branch", "main")
    created = _api("POST", f"/repos/{slug}/pulls",
                   {"title": title, "body": body, "base": base, "head": head, "draft": draft})
    return {"number": created.get("number"), "url": created.get("html_url")}


def comment(root: Path, number: int, body: str) -> dict:
    created = _api("POST", f"/repos/{repository_slug(root)}/issues/{int(number)}/comments", {"body": body})
    return {"url": created.get("html_url")}
