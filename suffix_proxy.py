# suffix_proxy.py (Codespaces Public Port / Path-based version)
import os, re, requests
from flask import Flask, request, Response
from bs4 import BeautifulSoup
from urllib.parse import urlsplit, urlunsplit, quote, unquote

BASE_URL = os.environ.get("BASE_URL", "").rstrip("/")
PORT = int(os.environ.get("PORT", "8080"))

app = Flask(__name__)
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "Mozilla/5.0 (SuffixProxy/1.0)"

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-length",
    "content-encoding", "accept-encoding",
}

def to_proxy_url(url: str) -> str:
    if not url:
        return url
    if url.startswith("//"):
        url = "http:" + url
    parts = urlsplit(url)
    if not parts.scheme:
        return url
    if parts.scheme not in ("http", "https"):
        return url
    if BASE_URL and url.startswith(BASE_URL):
        return url
    encoded = quote(url, safe="")
    return f"{BASE_URL}/p/{encoded}"

def rewrite_html(html: str) -> str:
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
                el[attr] = to_proxy_url(el[attr])

    for el in soup.find_all(["img", "source"]):
        srcset = el.get("srcset")
        if srcset:
            out = []
            for part in srcset.split(","):
                bits = part.strip().split()
                if bits:
                    bits[0] = to_proxy_url(bits[0])
                    out.append(" ".join(bits))
            el["srcset"] = ", ".join(out)
    return str(soup)

def rewrite_css(css: str) -> str:
    return re.sub(
        r"url\((['\"]?)([^)'\"]+)\1\)",
        lambda m: f"url({m.group(1)}{to_proxy_url(m.group(2))}{m.group(1)})",
        css,
    )

def fetch(url, method, headers, data):
    last_err = None
    for scheme in ("https://", "http://"):
        u = url if url.startswith(("http://", "https://")) else scheme + url
        try:
            return SESSION.request(
                method, u, headers=headers, data=data,
                allow_redirects=False, timeout=20, stream=True,
            )
        except requests.RequestException as e:
            last_err = e
    raise last_err

@app.route("/", methods=["GET"])
def index():
    return Response(
        "<h1>Suffix Proxy (Path Mode)</h1>"
        "<p>Use: <code>/p/https://example.com/</code></p>"
        "<p>To generate links, append <code>/p/https://site.com/</code> to this page's URL.</p>",
        mimetype="text/html",
    )

@app.route("/p/<path:encoded>", methods=["GET", "POST"])
def proxy(encoded):
    target = unquote(encoded)
    if not target.startswith(("http://", "https://")):
        target = "https://" + target

    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in HOP_BY_HOP and k.lower() not in ("host", "x-forwarded-host")
    }
    data = request.get_data() if request.method in ("POST", "PUT", "PATCH") else None
    upstream = fetch(target, request.method, fwd_headers, data)

    headers = {}
    for k, v in upstream.headers.items():
        lk = k.lower()
        if lk in HOP_BY_HOP or lk in ("content-security-policy", "x-frame-options"):
            continue
        if lk == "location":
            v = to_proxy_url(v)
        headers[k] = v

    ctype = upstream.headers.get("content-type", "")
    if "text/html" in ctype:
        body = rewrite_html(upstream.text)
    elif "text/css" in ctype:
        body = rewrite_css(upstream.text)
    else:
        body = upstream.content

    return Response(body, status=upstream.status_code, headers=headers)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
