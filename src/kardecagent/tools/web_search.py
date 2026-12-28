from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryFile

import httpx

from .web import _validate_url, validate_domain_policy

MAX_QUERY_LENGTH = 500
MAX_RESULTS = 10
MAX_PAGE_BYTES = 32_000
DEFAULT_TIMEOUT_SECONDS = 12.0


def search_github_repositories(query: str, *, limit: int = 8, timeout: float = DEFAULT_TIMEOUT_SECONDS, allow_domains: tuple[str, ...] = (), deny_domains: tuple[str, ...] = ()) -> list[dict[str, str]]:
    """Search public GitHub repositories through the official read-only Search API."""
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_LENGTH:
        raise ValueError("Informe uma pesquisa GitHub entre 1 e 500 caracteres.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RESULTS:
        raise ValueError("limit deve estar entre 1 e 10.")
    validate_domain_policy("https://api.github.com/search/repositories", allow_domains=allow_domains, deny_domains=deny_domains)
    response = httpx.get(
        "https://api.github.com/search/repositories",
        params={"q": query.strip(), "per_page": limit, "sort": "stars", "order": "desc"},
        headers={"Accept": "application/vnd.github+json", "User-Agent": "KardecAgent/1.0"},
        timeout=timeout,
        follow_redirects=False,
    )
    response.raise_for_status()
    payload = response.json()
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("GitHub retornou uma resposta de pesquisa inválida.")
    results: list[dict[str, str]] = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        url = item.get("html_url")
        name = item.get("full_name")
        if not isinstance(url, str) or not url.startswith("https://github.com/") or not isinstance(name, str):
            continue
        validate_domain_policy(url, allow_domains=allow_domains, deny_domains=deny_domains)
        description = item.get("description")
        language = item.get("language")
        stars = item.get("stargazers_count")
        details = []
        if isinstance(language, str) and language:
            details.append(language)
        if isinstance(stars, int) and not isinstance(stars, bool):
            details.append(f"{stars:,} stars")
        results.append({
            "title": name[:300],
            "url": url,
            "snippet": " · ".join(details) + ((" — " + description[:700]) if isinstance(description, str) and description else ""),
        })
    return results


def fetch_page_with_obscura(url: str, *, executable: str | None = None, timeout: float = 15.0, allow_domains: tuple[str, ...] = (), deny_domains: tuple[str, ...] = ()) -> dict[str, str]:
    """Read a public page through Obscura without stealth or private-network access."""
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("URL inválida ou muito longa.")
    _validate_url(url, allow_domains=allow_domains, deny_domains=deny_domains)
    binary = executable or find_obscura()
    if not binary:
        raise FileNotFoundError("Obscura não está instalado ou não foi encontrado no PATH.")
    if not 1 <= timeout <= 30:
        raise ValueError("timeout deve estar entre 1 e 30 segundos.")
    with TemporaryFile() as stdout_file, TemporaryFile() as stderr_file:
        completed = subprocess.run(
            [binary, "fetch", url, "--dump", "markdown", "--timeout", str(int(timeout)), "--wait-until", "domcontentloaded", "--quiet"],
            stdout=stdout_file, stderr=stderr_file, timeout=timeout + 3, check=False,
         stdin=subprocess.DEVNULL)
        stdout_file.seek(0, 2)
        output_size = stdout_file.tell()
        stdout_file.seek(0)
        output = stdout_file.read(MAX_PAGE_BYTES).decode("utf-8", errors="replace")
        stderr_file.seek(0)
        detail = stderr_file.read(4000).decode("utf-8", errors="replace").strip()
    if completed.returncode != 0:
        raise RuntimeError((detail or output or "Obscura não conseguiu abrir a página.")[:1000])
    return {"url": url, "markdown": output, "truncated": str(output_size > MAX_PAGE_BYTES).lower()}


def find_obscura() -> str | None:
    """KARDECAGENT_OBSCURA_PATH, then ~/.kardecagent/bin, then PATH."""
    configured = os.getenv("KARDECAGENT_OBSCURA_PATH", "").strip()
    local = Path.home() / ".kardecagent" / "bin" / ("obscura.exe" if os.name == "nt" else "obscura")
    for candidate in (configured, str(local)):
        if candidate and Path(candidate).is_file():
            return candidate
    return shutil.which("obscura")


def obscura_available() -> bool:
    return find_obscura() is not None
