#!/usr/bin/env python3
"""Polite catalog index crawler. Stdlib only, robots-respecting, low rate."""

import html, json, os, re, sys, time, tomllib
import urllib.request, urllib.robotparser, urllib.error
from urllib.parse import urlparse, urljoin, quote_plus, unquote

UA = "CatalogIndex/1.0 (polite catalog indexer)"
CFG = tomllib.load(open(os.environ.get("CONFIG", "config.toml"), "rb"))
RUN, FILT, DISC = CFG["run"], CFG["filter"], CFG["discovery"]
DEADLINE = time.time() + int(os.environ.get("MINUTES", RUN["minutes"])) * 60
MAX_STORES = int(os.environ.get("MAX_STORES", RUN["max_stores"]))
OUT = open(os.environ.get("OUT", "out.jsonl"), "a", encoding="utf-8")
_robots = {}


def fetch(url):
    if time.time() > DEADLINE:
        return None, ""
    host = urlparse(url).netloc
    if host not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(f"{urlparse(url).scheme}://{host}/robots.txt")
        try:
            rp.read()
        except Exception:
            rp = None
        _robots[host] = rp
    rp = _robots[host]
    if rp is not None and not rp.can_fetch(UA, url):
        return None, "robots"
    time.sleep(RUN["delay_seconds"])
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept-Language": "en"}
    )
    try:
        with urllib.request.urlopen(req, timeout=RUN["timeout_seconds"]) as r:
            if "html" not in r.headers.get("Content-Type", "html"):
                return r.status, ""
            return r.status, r.read(600_000).decode(errors="ignore")
    except Exception as e:
        return getattr(e, "code", None), type(e).__name__


def links(base, body):
    out = []
    for m in re.finditer(r'href=["\']([^"\']+)["\']', body, re.I):
        u = urljoin(base, html.unescape(m.group(1)))
        if u.startswith("http"):
            out.append(u.split("#")[0])
    return out


def discover():
    seen = set()
    for q in DISC["queries"]:
        for page in range(RUN["pages_per_query"]):
            if time.time() > DEADLINE:
                return
            found = []
            for url in (
                f"https://lite.duckduckgo.com/lite/?q={quote_plus(q)}&s={page * 30}",
                f"https://www.bing.com/search?format=rss&q={quote_plus(q)}&count=20&first={page * 20 + 1}",
            ):
                status, body = fetch(url)
                if not body or status != 200:
                    continue
                found += [unquote(x) for x in re.findall(r'uddg=([^&"]+)', body)]
                found += re.findall(r"<link>(https?://[^<]+)</link>", body)
                found += links(url, body)
            for u in found:
                host = urlparse(u).netloc.lower().removeprefix("www.")
                if any(
                    host == d or host.endswith("." + d) for d in DISC["skip_domains"]
                ):
                    continue
                if "bing." in host or "microsoft" in host:
                    continue
                key = u if "etsy.com/shop/" in u else host
                if key in seen:
                    continue
                seen.add(key)
                yield u if "etsy.com/shop/" in u else f"https://{host}/"


PRICE = re.compile(r"(?:\$|USD|€|£)\s?([\d,]+(?:\.\d{2})?)|Rp\s?([\d.]{6,})", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
IG = re.compile(
    r"instagram\.com/([\w.]+)|@([\w.]{3,30})\s+(?:on\s+)?(?:instagram|ig)\b", re.I
)


def analyze(start):
    pages, queue, visited = [], [start], set()
    prices, emails, igs = [], set(), set()
    mannequin = human = 0
    catalog_urls, product_urls = [], []
    while queue and len(pages) < 4 and time.time() <= DEADLINE:
        url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        status, body = fetch(url)
        if status != 200 or not body:
            continue
        pages.append(url)
        text = re.sub(r"<[^>]+>", " ", body)
        for m in PRICE.finditer(text):
            v = m.group(1) or m.group(2)
            try:
                n = float(
                    v.replace(",", "").replace(".", "")
                    if m.group(2)
                    else v.replace(",", "")
                )
                prices.append(round(n / 16000, 2) if m.group(2) else n)
            except ValueError:
                pass
        emails.update(
            e.lower()
            for e in EMAIL.findall(text)
            if not e.lower().endswith((".png", ".jpg", ".gif", ".webp"))
        )
        for m in IG.finditer(body):
            h = (m.group(1) or m.group(2) or "").strip(".")
            if h and h.lower() not in ("p", "reel", "explore", "accounts"):
                igs.add("@" + h)
        low = body.lower()
        mannequin += sum(
            low.count(k)
            for k in (
                "mannequin",
                "dress form",
                "dress-form",
                "flat lay",
                "flat-lay",
                "ghost mannequin",
            )
        )
        human += sum(
            low.count(k)
            for k in ("model wears", "on model", "model is wearing", "worn by")
        )
        for u in links(url, body):
            if urlparse(u).netloc != urlparse(start).netloc:
                continue
            lu = u.lower()
            if any(
                x in lu for x in (".css", ".js", ".png", ".jpg", ".svg", "${", "/cdn/")
            ):
                continue
            if "/products/" in lu or "/product/" in lu or "/listing/" in lu:
                if u not in product_urls:
                    product_urls.append(u)
            elif any(
                k in lu for k in ("dress", "collection", "shop", "catalog", "contact")
            ):
                if u not in catalog_urls:
                    catalog_urls.append(u)
                if u not in visited and len(queue) < 3:
                    queue.append(u)
    if not pages:
        return None
    prices = sorted(p for p in prices if 5 <= p <= 100000)
    above = [p for p in prices if p >= FILT["min_price_majority"]]
    band = [p for p in prices if FILT["price_band_low"] <= p <= FILT["price_band_high"]]
    score = 0
    score += 3 if prices and len(above) / len(prices) >= 0.5 else 0
    score += 2 if band else 0
    score += 2 if emails or igs else 0
    score += 2 if mannequin > 0 else 0
    score -= 3 if human > 2 else 0
    score += 1 if product_urls else 0
    return {
        "store": urlparse(start).netloc,
        "start_url": start,
        "pages": pages,
        "catalog_urls": catalog_urls[:8],
        "product_urls": product_urls[:12],
        "price_count": len(prices),
        "price_min": prices[0] if prices else None,
        "price_max": prices[-1] if prices else None,
        "pct_above_150": round(len(above) / len(prices), 2) if prices else 0,
        "band_200_700_count": len(band),
        "emails": sorted(emails)[:5],
        "instagram": sorted(igs)[:5],
        "mannequin_signals": mannequin,
        "human_signals": human,
        "score": score,
        "ts": int(time.time()),
    }


def main():
    n = 0
    for start in discover():
        if n >= MAX_STORES or time.time() > DEADLINE:
            break
        row = analyze(start)
        if row:
            OUT.write(json.dumps(row, ensure_ascii=False) + "\n")
            OUT.flush()
            n += 1
    OUT.write(json.dumps({"summary": True, "stores": n, "ts": int(time.time())}) + "\n")
    OUT.close()


if __name__ == "__main__":
    main()
