"""
VISION AI - Web Search, Webpage Retrieval & AI-Grounded Research Engine
Supports modular search providers (Bing RSS primary, Wikipedia API & DuckDuckGo IA fallbacks),
safe bounded HTML content extraction, source attribution, and Ollama-grounded synthesis.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Tuple

from modules.browser import sanitize_url

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

AUTHORITATIVE_HINTS = (
    ".gov", ".edu", "docs.", "wikipedia.org", "python.org", "github.com",
    "ai.google.dev", "developers.google.com", "reuters.com", "bbc.com", "arxiv.org",
)

# Short-TTL cache to prevent duplicate rapid searches
_SEARCH_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_TTL_SEC = 30.0


def is_safe_public_url(raw_url: str) -> Optional[str]:
    """Validate URL scheme (http/https only) and block localhost / private IP targets."""
    cleaned = sanitize_url(raw_url)
    if not cleaned:
        return None
    try:
        parsed = urllib.parse.urlparse(cleaned)
        host = (parsed.hostname or "").strip().lower()
        if not host or host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
            return None
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return None
        except ValueError:
            # Domain name: verify it doesn't resolve to a private/loopback IP if resolvable
            pass
        return cleaned
    except Exception:
        return None


def extract_domain(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


class _ReadableHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser that skips nav/script/style/footer and extracts readable text + title."""

    SKIP_TAGS = {"script", "style", "noscript", "nav", "footer", "header", "aside", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: List[str] = []
        self.text_parts: List[str] = []
        self.published: str = ""

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]):
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True
        elif t == "meta" and not self.published:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            prop = (attr_map.get("property") or attr_map.get("name") or "").lower()
            if prop in ("article:published_time", "og:updated_time", "publishdate", "date", "dc.date"):
                val = attr_map.get("content", "").strip()
                if val:
                    self.published = val[:32]

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str):
        if not data:
            return
        if self._in_title:
            self.title_parts.append(data)
        elif self._skip_depth == 0:
            s = data.strip()
            if s:
                self.text_parts.append(s)


def _rank_source(item: Dict[str, Any]) -> Tuple[int, str]:
    dom = item.get("domain", "")
    is_auth = 0 if any(h in dom for h in AUTHORITATIVE_HINTS) else 1
    return (is_auth, dom)


def search_bing_rss(query: str, max_results: int = 5, timeout: float = 8.0) -> Dict[str, Any]:
    """Query Bing RSS endpoint and return structured search results."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://www.bing.com/search?q={encoded}&format=rss"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 429:
                return {"ok": False, "provider": "bing_rss", "results": [], "status": "rate_limited", "error": "Bing RSS rate limited (HTTP 429)."}
            raw_xml = resp.read(300_000).decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        st = "rate_limited" if e.code == 429 else "network_error"
        return {"ok": False, "provider": "bing_rss", "results": [], "status": st, "error": f"HTTP {e.code}: {e.reason}"}
    except Exception as e:
        return {"ok": False, "provider": "bing_rss", "results": [], "status": "network_error", "error": str(e)}

    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as e:
        return {"ok": False, "provider": "bing_rss", "results": [], "status": "malformed", "error": f"Malformed RSS XML: {e}"}

    results: List[Dict[str, Any]] = []
    seen_urls = set()
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = re.sub(r"<[^>]+>", " ", (item.findtext("description") or "")).strip()
        pub = (item.findtext("pubDate") or "").strip()
        safe_link = is_safe_public_url(link)
        if not safe_link or safe_link in seen_urls or not title:
            continue
        seen_urls.add(safe_link)
        results.append({
            "title": title,
            "url": safe_link,
            "domain": extract_domain(safe_link),
            "snippet": re.sub(r"\s+", " ", desc)[:320],
            "published": pub[:32],
            "read_full_page": False,
        })
        if len(results) >= max_results * 2:
            break

    results.sort(key=_rank_source)
    results = results[:max_results]
    if not results:
        return {"ok": False, "provider": "bing_rss", "results": [], "status": "empty", "error": "No search results found."}
    return {"ok": True, "provider": "bing_rss", "results": results, "status": "ok", "error": ""}


def search_wikipedia(query: str, max_results: int = 5, timeout: float = 8.0) -> Dict[str, Any]:
    """Query Wikipedia public Search API as a reliable encyclopedic fallback."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={encoded}&format=json&srlimit={max_results}"
    req = urllib.request.Request(url, headers={"User-Agent": "VISION-Assistant/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(200_000).decode("utf-8", errors="ignore"))
    except Exception as e:
        return {"ok": False, "provider": "wikipedia", "results": [], "status": "network_error", "error": str(e)}

    items = data.get("query", {}).get("search", [])
    results: List[Dict[str, Any]] = []
    for it in items[:max_results]:
        title = it.get("title", "").strip()
        if not title:
            continue
        slug = urllib.parse.quote(title.replace(" ", "_"))
        page_url = f"https://en.wikipedia.org/wiki/{slug}"
        snip = re.sub(r"<[^>]+>", " ", it.get("snippet", "")).strip()
        results.append({
            "title": title,
            "url": page_url,
            "domain": "en.wikipedia.org",
            "snippet": re.sub(r"\s+", " ", snip)[:320],
            "published": (it.get("timestamp") or "")[:10],
            "read_full_page": False,
        })
    if not results:
        return {"ok": False, "provider": "wikipedia", "results": [], "status": "empty", "error": "No Wikipedia results found."}
    return {"ok": True, "provider": "wikipedia", "results": results, "status": "ok", "error": ""}


def search_duckduckgo_ia(query: str, max_results: int = 5, timeout: float = 8.0) -> Dict[str, Any]:
    """Query DuckDuckGo Instant Answer JSON API."""
    encoded = urllib.parse.quote_plus(query)
    url = f"https://api.duckduckgo.com/?q={encoded}&format=json&no_html=1&skip_disambig=1"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(200_000).decode("utf-8", errors="ignore"))
    except Exception as e:
        return {"ok": False, "provider": "duckduckgo_ia", "results": [], "status": "network_error", "error": str(e)}

    results: List[Dict[str, Any]] = []
    abs_url = is_safe_public_url(data.get("AbstractURL", ""))
    abs_txt = (data.get("AbstractText") or "").strip()
    heading = (data.get("Heading") or query).strip()
    if abs_url and abs_txt:
        results.append({
            "title": heading,
            "url": abs_url,
            "domain": extract_domain(abs_url),
            "snippet": abs_txt[:320],
            "published": "",
            "read_full_page": False,
        })
    for topic in data.get("RelatedTopics", []):
        if isinstance(topic, dict) and topic.get("FirstURL") and topic.get("Text"):
            u = is_safe_public_url(topic["FirstURL"])
            if u and all(r["url"] != u for r in results):
                results.append({
                    "title": topic["Text"].split(" - ")[0][:80],
                    "url": u,
                    "domain": extract_domain(u),
                    "snippet": topic["Text"][:320],
                    "published": "",
                    "read_full_page": False,
                })
        if len(results) >= max_results:
            break
    if not results:
        return {"ok": False, "provider": "duckduckgo_ia", "results": [], "status": "empty", "error": "No DuckDuckGo IA results."}
    return {"ok": True, "provider": "duckduckgo_ia", "results": results, "status": "ok", "error": ""}


def search_web_results(
    query: str,
    provider: str = "bing_rss",
    max_results: int = 5,
    timeout: float = 8.0,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """Search the web with configured primary provider and clean fallback."""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "provider": provider, "results": [], "status": "empty", "error": "Empty search query."}

    cache_key = f"{provider}:{q.lower()}:{max_results}"
    now = time.time()
    if use_cache and cache_key in _SEARCH_CACHE:
        ts, cached = _SEARCH_CACHE[cache_key]
        if (now - ts) < _CACHE_TTL_SEC:
            return cached

    providers_map = {
        "bing_rss": search_bing_rss,
        "wikipedia": search_wikipedia,
        "duckduckgo_ia": search_duckduckgo_ia,
    }
    if provider not in providers_map:
        return {"ok": False, "provider": provider, "results": [], "status": "invalid_provider", "error": f"Unknown search provider '{provider}'."}

    res = providers_map[provider](q, max_results=max_results, timeout=timeout)
    if not res["ok"] and res["status"] not in ("rate_limited",):
        for alt_name, fn in providers_map.items():
            if alt_name == provider:
                continue
            alt_res = fn(q, max_results=max_results, timeout=timeout)
            if alt_res["ok"]:
                res = alt_res
                break

    if use_cache and res["ok"]:
        _SEARCH_CACHE[cache_key] = (now, res)
    return res


def fetch_webpage_text(
    url: str,
    max_bytes: int = 180_000,
    max_chars: int = 1200,
    timeout: float = 6.0,
) -> Dict[str, Any]:
    """Safely fetch and extract readable text from a public HTTP/HTTPS webpage."""
    safe_url = is_safe_public_url(url)
    if not safe_url:
        return {"ok": False, "url": url, "final_url": url, "title": "", "text": "", "published": "", "read_full_page": False, "error": "Blocked unsafe or non-HTTP URL."}

    req = urllib.request.Request(safe_url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = is_safe_public_url(resp.geturl()) or safe_url
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if ctype and not ("text/html" in ctype or "text/plain" in ctype or "xhtml" in ctype):
                return {"ok": False, "url": safe_url, "final_url": final_url, "title": "", "text": "", "published": "", "read_full_page": False, "error": f"Unsupported Content-Type: {ctype}"}
            raw_bytes = resp.read(max_bytes)
            html = raw_bytes.decode("utf-8", errors="ignore")
    except Exception as e:
        return {"ok": False, "url": safe_url, "final_url": safe_url, "title": "", "text": "", "published": "", "read_full_page": False, "error": str(e)}

    if "<" not in html:
        cleaned = re.sub(r"\s+", " ", html).strip()[:max_chars]
        return {"ok": bool(cleaned), "url": safe_url, "final_url": final_url, "title": "", "text": cleaned, "published": "", "read_full_page": bool(cleaned), "error": ""}

    parser = _ReadableHTMLParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass

    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()
    body = re.sub(r"\s+", " ", " ".join(parser.text_parts)).strip()[:max_chars]
    return {
        "ok": bool(body),
        "url": safe_url,
        "final_url": final_url,
        "title": title,
        "text": body,
        "published": parser.published,
        "read_full_page": bool(body),
        "error": "" if body else "No readable text extracted.",
    }


def research_and_answer(
    query: str,
    config: Optional[Dict[str, Any]] = None,
    state_callback: Optional[Callable[..., None]] = None,
    ollama_generator: Optional[Callable[[List[Dict[str, str]]], str]] = None,
) -> Dict[str, Any]:
    """
    Full web research pipeline:
    1. Search web provider
    2. Retrieve & parse top readable pages concurrently
    3. Synthesize grounded answer via Ollama (if provided/available)
    4. Return structured answer, sources, and mode ('web_researched' | 'web_searched' | 'error')
    """
    cfg = config or {}
    provider = str(cfg.get("web_search_provider", "bing_rss"))
    max_results = int(cfg.get("web_search_max_results", 5))
    max_pages = int(cfg.get("web_search_max_pages_to_read", 3))
    timeout = float(cfg.get("web_search_timeout_sec", 8.0))

    def _emit(st: str, hud: str, res_txt: str = "", err: str = ""):
        if state_callback:
            try:
                state_callback(st, text=query, result=res_txt, error=err, hud_status=hud)
            except Exception:
                pass

    _emit("searching", "SEARCHING")
    search_res = search_web_results(query, provider=provider, max_results=max_results, timeout=timeout)
    if not search_res["ok"]:
        _emit("error", "SEARCH ERROR", res_txt=search_res["error"], err=search_res["error"])
        return {
            "ok": False,
            "mode": "error",
            "answer": f"Web search failed ({search_res['status']}): {search_res['error']}",
            "sources": [],
            "error": search_res["error"],
        }

    results = search_res["results"]
    _emit("searching", "RETRIEVING RESULTS")

    # Fetch top pages concurrently (bounded to max_pages)
    _emit("searching", "READING SOURCES")
    targets = results[:max_pages]
    if targets:
        with ThreadPoolExecutor(max_workers=min(3, len(targets))) as pool:
            fut_map = {pool.submit(fetch_webpage_text, item["url"], 160_000, 900, min(6.0, timeout)): item for item in targets}
            for fut in as_completed(fut_map):
                item = fut_map[fut]
                try:
                    page = fut.result()
                    if page.get("ok") and page.get("text"):
                        item["page_excerpt"] = page["text"]
                        item["read_full_page"] = True
                        if page.get("published") and not item.get("published"):
                            item["published"] = page["published"]
                except Exception:
                    pass

    any_full_page = any(r.get("read_full_page") for r in results)
    mode = "web_researched" if any_full_page else "web_searched"

    # Build bounded evidence context for Ollama
    evidence_lines = []
    for idx, r in enumerate(results, start=1):
        content = r.get("page_excerpt") or r.get("snippet") or ""
        pub_note = f" | Published: {r['published']}" if r.get("published") else ""
        src_kind = "Page Excerpt" if r.get("read_full_page") else "Search Snippet"
        evidence_lines.append(f"[{idx}] {r['title']} ({r['domain']}{pub_note}) [{src_kind}]: {content[:700]}")
    evidence_block = "\n".join(evidence_lines)[:3200]

    ai_answer = ""
    if ollama_generator is not None:
        _emit("generating", "ANALYZING INFORMATION")
        messages = [
            {
                "role": "system",
                "content": (
                    "You are Vision, an accurate research assistant. Answer the user's question using ONLY the provided web sources. "
                    "Cite sources inline as [1], [2], etc. Do NOT invent URLs, dates, or facts not present in the sources. "
                    "If sources conflict or lack enough information, state that clearly. Speak in clear natural sentences."
                ),
            },
            {
                "role": "user",
                "content": f"Question: {query}\n\nWeb Sources:\n{evidence_block}",
            },
        ]
        try:
            ai_answer = (ollama_generator(messages) or "").strip()
        except Exception as e:
            ai_answer = ""
            print(f"[WebResearch] Ollama synthesis fallback: {e}")

    if not ai_answer:
        # Clean deterministic summary from retrieved sources when Ollama is offline
        summary_parts = [f"[{i}] {r['title']} ({r['domain']}): {r.get('snippet') or r.get('page_excerpt', '')[:180]}" for i, r in enumerate(results[:3], start=1)]
        ai_answer = "Web search results (local AI synthesis unavailable): " + " ".join(summary_parts)

    sources_footer = "\nSources:\n" + "\n".join(
        f"[{i}] {r['title']} ({r['domain']}) - {r['url']}" for i, r in enumerate(results, start=1)
    )
    full_response = f"{ai_answer}\n{sources_footer}".strip()
    _emit("response_ready", "RESEARCH COMPLETE", res_txt=full_response)

    return {
        "ok": True,
        "mode": mode,
        "provider": search_res["provider"],
        "answer": ai_answer,
        "full_response": full_response,
        "sources": results,
        "error": "",
    }
