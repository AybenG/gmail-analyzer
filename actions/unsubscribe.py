"""
Safe unsubscribe handling.
Parses List-Unsubscribe headers and executes only vetted methods.
Nothing here sends email or modifies Gmail — it only does HTTP POST
(one-click RFC 8058) or opens a browser link.
"""
import re
import urllib.parse

# URLs matching these patterns are rejected before any network call.
_SUSPICIOUS = [
    re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}"),  # bare IP
    re.compile(r"bit\.ly|tinyurl|t\.co|goo\.gl|ow\.ly", re.I),  # shorteners
    re.compile(r"javascript:", re.I),
    re.compile(r"^data:", re.I),
]


def parse_list_unsubscribe(header_value: str, post_header: str = "") -> dict:
    """
    Parse raw List-Unsubscribe and List-Unsubscribe-Post headers.
    Returns:
        {
          "method": "one_click" | "http" | "mailto" | "none",
          "url": str | None,
          "mailto": str | None,
        }
    Priority: one_click > http > mailto > none
    """
    if not header_value:
        return {"method": "none", "url": None, "mailto": None}

    # Extract all <...> tokens from the header.
    tokens = re.findall(r"<([^>]+)>", header_value)
    http_url = None
    mailto = None

    for token in tokens:
        t = token.strip()
        if (t.startswith("https://") or t.startswith("http://")) and not _is_suspicious(t):
            http_url = http_url or t  # keep first valid URL
        elif t.lower().startswith("mailto:"):
            mailto = mailto or t[7:]

    is_one_click = bool(post_header and "one-click" in post_header.lower())

    if http_url and is_one_click:
        return {"method": "one_click", "url": http_url, "mailto": mailto}
    if http_url:
        return {"method": "http", "url": http_url, "mailto": mailto}
    if mailto:
        return {"method": "mailto", "url": None, "mailto": mailto}
    return {"method": "none", "url": None, "mailto": None}


def execute_one_click_unsubscribe(url: str) -> dict:
    """
    Perform RFC 8058 one-click unsubscribe via HTTP POST.
    Only called after user approval; never called automatically.
    Returns {"success": bool, "status_code": int|None, "error": str|None}
    """
    import requests

    if _is_suspicious(url):
        return {"success": False, "status_code": None, "error": "URL failed safety check — not executing"}

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("https", "http"):
        return {"success": False, "status_code": None, "error": f"Unexpected scheme: {parsed.scheme}"}

    try:
        resp = requests.post(
            url,
            data={"List-Unsubscribe": "One-Click"},
            headers={"User-Agent": "GmailAnalyzer-Unsubscribe/2.0"},
            timeout=15,
            allow_redirects=True,
        )
        ok = resp.status_code in range(200, 400)
        return {"success": ok, "status_code": resp.status_code, "error": None if ok else f"HTTP {resp.status_code}"}
    except requests.RequestException as exc:
        return {"success": False, "status_code": None, "error": str(exc)}


def _is_suspicious(url: str) -> bool:
    return any(p.search(url) for p in _SUSPICIOUS)
