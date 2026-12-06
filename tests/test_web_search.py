from __future__ import annotations

from types import SimpleNamespace

import pytest

from kardecagent.tools import web_search


def test_search_web_parses_results_and_limits(monkeypatch):
    class Response:
        content = b"<html><div class=\"result\"><a class=\"result__a\" href=\"https://example.org/path\">Example Site</a><a class=\"result__snippet\">Useful snippet</a></div></html>"
        text = content.decode()
        def raise_for_status(self):
            return None
    monkeypatch.setattr(web_search.httpx, "get", lambda *args, **kwargs: Response())
    results = web_search.search_web("test query", limit=2)
    assert results == [{"title": "Example Site", "url": "https://example.org/path", "snippet": "Useful snippet"}]


@pytest.mark.parametrize("query,limit", [("", 1), ("x" * 501, 1), ("valid", 0), ("valid", 11), ("valid", True)])
def test_search_web_rejects_invalid_arguments(query, limit):
    with pytest.raises(ValueError):
        web_search.search_web(query, limit=limit)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "http://127.0.0.1/admin",
    "http://localhost/",
    "http://192.168.1.10/",
    "https://user:secret@example.org/",
])
def test_obscura_fetch_rejects_unsafe_urls(url):
    with pytest.raises(ValueError):
        web_search.fetch_page_with_obscura(url, executable="obscura")


def test_obscura_fetch_does_not_enable_stealth_or_private_network(monkeypatch):
    calls = {}
    monkeypatch.setattr(web_search.shutil, "which", lambda _: "/usr/bin/obscura")
    def fake_run(args, **kwargs):
        calls["args"] = args
        kwargs["stdout"].write(b"# Page")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(web_search.subprocess, "run", fake_run)
    result = web_search.fetch_page_with_obscura("https://example.org")
    assert result["markdown"] == "# Page"
    assert "--stealth" not in calls["args"]
    assert "--allow-private-network" not in calls["args"]


def test_github_repository_search_uses_official_api(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {"items": [{"full_name": "owner/project", "html_url": "https://github.com/owner/project", "description": "Example", "language": "Rust", "stargazers_count": 12}]}
    calls = {}
    def fake_get(url, **kwargs):
        calls["url"] = url
        return Response()
    monkeypatch.setattr(web_search.httpx, "get", fake_get)
    results = web_search.search_github_repositories("browser automation")
    assert calls["url"] == "https://api.github.com/search/repositories"
    assert results[0]["title"] == "owner/project"
    assert "Rust" in results[0]["snippet"]
    assert "12 stars" in results[0]["snippet"]
