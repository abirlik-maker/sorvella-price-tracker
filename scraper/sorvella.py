"""Our own products and prices, from the shop's public /products.json (Shopify)."""
import json
import time
from pathlib import Path

import requests
from .util import parse_ml

BASE = "https://sorvellaperfume.pl"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept": "application/json", "Accept-Language": "pl-PL,pl;q=0.9"}
WAITS = (0, 20, 60)                 # the shop answers 429 when it thinks we ask too often
LAST = Path(__file__).resolve().parent.parent / "docs" / "data" / "latest.json"



class _ChromeResp:
    def __init__(self, status, text):
        self.status_code, self.text = status, text
    def json(self):
        import json
        return json.loads(self.text)
    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} (via Chrome)")


def _get_products(page):
    """Plain request first; if Shopify answers 429, read the same URL through Chrome."""
    r = requests.get(f"{BASE}/products.json", params={"limit": 250, "page": page}, headers=HEADERS, timeout=30)
    if r.status_code != 429:
        return r
    import os
    from pathlib import Path
    from playwright.sync_api import sync_playwright
    print("sorvellaperfume.pl said 429 to the script, reading it through Chrome instead", flush=True)
    url = f"{BASE}/products.json?limit=250&page={page}"
    cdp = os.getenv("BASE_CDP")
    with sync_playwright() as pw:
        if cdp:
            ctx = pw.chromium.connect_over_cdp(cdp).contexts[0]
        else:
            ctx = pw.chromium.launch_persistent_context(
                str(Path.home() / ".sorvella-profile" / "shop"), headless=False,
                channel=os.getenv("BROWSER_CHANNEL") or "chrome")
        pg = ctx.new_page()
        pg.goto(BASE, wait_until="domcontentloaded", timeout=60000)
        status, text = pg.evaluate("async u => { const r = await fetch(u); return [r.status, await r.text()]; }", url)
        pg.close()
        if not cdp:
            ctx.close()
    return _ChromeResp(status, text)

def sized(src, width=200):
    """Ask the Shopify CDN for a small image."""
    if not src:
        return None
    return f'{src}{"&" if "?" in src else "?"}width={width}'


def image_for(product, variant):
    src = (variant.get("featured_image") or {}).get("src")
    if not src and product.get("images"):
        src = product["images"][0].get("src")
    return sized(src)


def _get(page):
    r = None
    for wait in WAITS:
        if wait:
            print(f"sorvellaperfume.pl said {r.status_code}, retrying in {wait}s", flush=True)
            time.sleep(wait)
        r = _get_products(page)
        if r.status_code not in (429, 502, 503):
            break
    r.raise_for_status()
    return r.json().get("products", [])


def _from_last_run():
    """Fallback: our product list and prices from the previous run."""
    d = json.loads(LAST.read_text(encoding="utf-8"))
    keep = ("id", "title", "size_ml", "our_price", "url", "image")
    out = [{k: p.get(k) for k in keep} for p in d["products"]]
    print(f"WARNING: could not read sorvellaperfume.pl, using our {len(out)} products and prices "
          f"from the previous run ({d['generated_at'][:10]})", flush=True)
    return out


def fetch_products(exclude_types=()):
    out, page = [], 1
    try:
        while True:
            items = _get(page)
            if not items:
                break
            for p in items:
                if p.get("product_type") in exclude_types:
                    continue
                multi = len(p["variants"]) > 1
                for v in p["variants"]:
                    if not v.get("available", True):
                        continue
                    vt = v.get("title") if multi else ""
                    out.append({
                        "id": f'{p["handle"]}-{v["id"]}' if multi else p["handle"],
                        "title": f'{p["title"]} {vt}'.strip(),
                        "size_ml": parse_ml(vt, p["title"]),
                        "our_price": float(v["price"]),
                        "url": f'{BASE}/products/{p["handle"]}',
                        "image": image_for(p, v),
                    })
            page += 1
    except requests.RequestException as e:
        if LAST.exists():
            print(f"sorvellaperfume.pl: {e}", flush=True)
            return _from_last_run()
        raise
    return out
