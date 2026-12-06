from __future__ import annotations

import html
import ipaddress
import shutil
import subprocess
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from tempfile import TemporaryFile
from urllib.parse import parse_qs, urlsplit, urlunsplit

import httpx


MAX_QUERY_LENGTH = 500
MAX_RESULTS = 10
MAX_RESPONSE_BYTES = 2_000_000
MAX_PAGE_BYTES = 32_000
DEFAULT_TIMEOUT_SECONDS = 12.0


@dataclass(frozen=True)
class WebSearchResult:
    title: str
    url: str
    snippet: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


class _DuckDuckGoParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._capture: str | None = None
        self._parts: list[str] = []
        self._href = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if tag == "a" and "result__a" in classes:
            self._capture = "title"
            self._parts = []
            self._href = attributes.get("href") or ""
        elif tag in {"a", "div", "span"} and "result__snippet" in classes:
            self._capture = "snippet"
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._capture == "title" and tag == "a":
            title = " ".join("".join(self._parts).split())
            url = _normalize_search_result_url(self._href)
            if title and url:
                self.results.append({"title": title[:300], "url": url, "snippet": ""})
            self._capture = None
            self._parts = []
        elif self._capture == "snippet" and tag in {"a", "div", "span"}:
            snippet = " ".join("".join(self._parts).split())
            if snippet and self.results and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet[:1000]
            self._capture = None
            self._parts = []


def _normalize_search_result_url(raw_url: str) -> str | None:
    raw_url = html.unescape(raw_url.strip())
    if raw_url.startswith("//"):
        raw_url = "https:" + raw_url
    parsed = urlsplit(raw_url)
    if parsed.hostname in {"duckduckgo.com", "www.duckduckgo.com"}:
        target = parse_qs(parsed.query).get("uddg", [])
        if target:
            parsed = urlsplit(target[0])
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost") or host.endswith(".local"):
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_unspecified):
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))


def search_web(query: str, *, limit: int = 8, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_LENGTH:
        raise ValueError("Informe uma pesquisa entre 1 e 500 caracteres.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RESULTS:
        raise ValueError("limit deve estar entre 1 e 10.")
    if not 1 <= timeout <= 30:
        raise ValueError("timeout deve estar entre 1 e 30 segundos.")

    response = httpx.get(
        "https://html.duckduckgo.com/html/",
        params={"q": query.strip()},
        headers={"User-Agent": "KardecAgent/1.0 (read-only web search)"},
        timeout=timeout,
        follow_redirects=True,
    )
    response.raise_for_status()
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise ValueError("A resposta da pesquisa excedeu o limite permitido.")
    parser = _DuckDuckGoParser()
    parser.feed(response.text[:MAX_RESPONSE_BYTES].replace("\x00", ""))
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in parser.results:
        if item["url"] in seen:
            continue
        seen.add(item["url"])
        results.append(item)
        if len(results) >= limit:
            break
    return results


def fetch_page_with_obscura(url: str, *, executable: str | None = None, timeout: float = 15.0) -> dict[str, str]:
    """Read a public page through Obscura without stealth or private-network access."""
    safe_url = _normalize_search_result_url(url)
    if not safe_url:
        raise ValueError("A URL deve ser HTTP(S) pública e não pode conter credenciais ou apontar para rede privada.")
    binary = executable or shutil.which("obscura")
    if not binary:
        raise FileNotFoundError("Obscura não está instalado ou não foi encontrado no PATH.")
    if not 1 <= timeout <= 30:
        raise ValueError("timeout deve estar entre 1 e 30 segundos.")
    with TemporaryFile() as stdout_file, TemporaryFile() as stderr_file:
        completed = subprocess.run(
            [binary, "fetch", safe_url, "--dump", "markdown", "--timeout", str(int(timeout)), "--wait-until", "domcontentloaded", "--quiet"],
            stdout=stdout_file, stderr=stderr_file, timeout=timeout + 3, check=False,
        )
        stdout_file.seek(0, 2)
        output_size = stdout_file.tell()
        stdout_file.seek(0)
        output = stdout_file.read(MAX_PAGE_BYTES).decode("utf-8", errors="replace")
        stderr_file.seek(0)
        detail = stderr_file.read(4000).decode("utf-8", errors="replace").strip()
    if completed.returncode != 0:
        raise RuntimeError((detail or output or "Obscura não conseguiu abrir a página.")[:1000])
    return {"url": safe_url, "markdown": output, "truncated": str(output_size > MAX_PAGE_BYTES).lower()}
    return {"url": safe_url, "markdown": output, "truncated": str(len(completed.stdout) > MAX_PAGE_BYTES).lower()}

def search_github_repositories(query: str, *, limit: int = 8, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> list[dict[str, str]]:
    """Search public GitHub repositories through the official read-only Search API."""
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_LENGTH:
        raise ValueError("Informe uma pesquisa GitHub entre 1 e 500 caracteres.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RESULTS:
        raise ValueError("limit deve estar entre 1 e 10.")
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
        url = _normalize_search_result_url(item.get("html_url", ""))
        name = item.get("full_name")
        if not url or not isinstance(name, str):
            continue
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

def obscura_available() -> bool:
    return shutil.which("obscura") is not None
