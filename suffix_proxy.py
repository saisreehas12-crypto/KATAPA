# suffix_proxy.py
# pip install flask requests beautifulsoup4

import requests
from flask import Flask, request, Response
from bs4 import BeautifulSoup
from urllib.parse import urlsplit, urlunsplit

import os
PROXY_DOMAIN = os.environ.get("PROXY_DOMAIN", "proxy.local")
PROXY_PORT = os.environ.get("PROXY_PORT", "")
PROXY_SCHEME = "http"
PORT = 8080

app = Flask(__name__)
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "Mozilla/5.0 (SuffixProxy/1.0)"

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-length",
    "content-encoding", "accept-encoding",
}

# ---------------------------------------------------------------- helpers

def target_from_host(host_header: str):
    """example.com.proxy.local:8080 -> example.com"""
    h = host_header.split(":")[0].lower()
    suffix = "." + PROXY_DOMAIN.lower()
    if h.endswith(suffix):
        return h[: -len(suffix)]
    return None


def to_proxy_url(url: str, base_host: str) -> str:
    """Rewrite an absolute URL so it points back through this proxy."""
    if not url:
        return url
    if url.startswith("//"):            # protocol-relative
        url = "http:" + url
    parts = urlsplit(url)
    if not parts.scheme:                # relative — already proxied
        return url
    if parts.scheme not in ("http", "https"):
        return url
    netloc = parts.netloc
    if netloc.endswith("." + PROXY_DOMAIN):   # already rewritten
        return url
    new_netloc = f"{netloc}.{PROXY_DOMAIN}"
    return urlunsplit((PROXY_SCHEME, new_netloc, parts.path, parts.query, parts.fragment))


def rewrite_html(html: str, base_host: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    tag_attrs = {
        "a": "href", "area": "href", "link": "href",
        "img": "src", "script": "src", "iframe": "src",
        "source": "src", "audio": "src", "video": "poster",
        "form": "action",
    }
    for tag, attr in tag_attrs.items():
        for el in soup.find_all(tag):
            if el.get(attr):
                el[attr] = to_proxy_url(el[attr], base_host)

    for el in soup.find_all(["img", "source"]):
        srcset = el.get("srcset")
        if srcset:
            out = []
            for part in srcset.split(","):
                bits = part.strip().split()
                if bits:
                    bits[0] = to_proxy_url(bits[0], base_host)
                    out.append(" ".join(bits))
            el["srcset"] = ", ".join(out)
    return str(soup)


def rewrite_css(css: str, base_host: str) -> str:
    import re
    return re.sub(
        r"url\((['\"]?)([^)'\"]+)\1\)",
        lambda m: f"url({m.group(1)}{to_proxy_url(m.group(2), base_host)}{m.group(1)})",
        css,
    )


def fetch(target_host, path, query, method, headers, data):
    """Try HTTPS first, fall back to HTTP."""
    last_err = None
    for scheme in ("https", "http"):
        url = f"{scheme}://{target_host}{path}"
        if query:
            url += "?" + query
        try:
            return SESSION.request(
                method, url, headers=headers, data=data,
                allow_redirects=False, timeout=20, stream=True,
            )
        except requests.RequestException as e:
            last_err = e
    raise last_err


# ---------------------------------------------------------------- route

@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def proxy(path):
    target_host = target_from_host(request.host)
    if not target_host:
        return Response(
            f"Use http://<target-host>.{PROXY_DOMAIN}/ — e.g. "
            f"http://example.com.{PROXY_DOMAIN}/",
            status=400,
        )

    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in HOP_BY_HOP and k.lower() != "host"
    }
    fwd_headers["Host"] = target_host

    data = request.get_data() if request.method in ("POST", "PUT", "PATCH") else None
    upstream = fetch(target_host, "/" + path, request.query_string.decode(),
                     request.method, fwd_headers, data)

    # Rewrite response headers
    headers = {}
    for k, v in upstream.headers.items():
        lk = k.lower()
        if lk in HOP_BY_HOP or lk in ("content-security-policy", "x-frame-options"):
            continue
        if lk == "location":
            v = to_proxy_url(v, target_host)
        headers[k] = v

    ctype = upstream.headers.get("content-type", "")
    if "text/html" in ctype:
        body = rewrite_html(upstream.text, target_host)
    elif "text/css" in ctype:
        body = rewrite_css(upstream.text, target_host)
    else:
        body = upstream.content

    return Response(body, status=upstream.status_code, headers=headers)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
