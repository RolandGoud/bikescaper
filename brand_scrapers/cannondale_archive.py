"""Cannondale's road and gravel bikes of earlier model years, from Wayback Machine copies of cannondale.com.

Cannondale's site has had two layouts since 2017:

- 2017 - 2019: /en/<region>/Bike/ProductDetail?Id=<guid>, every bike under one address scheme, the spec list as
  <div class="cell"><h4>label</h4><p>value</p>, the model year in the folders of the page's images (MY19);
- 2020 on: /<locale>/bikes/<road|gravel|...>/<category>/<family>/<model>, the spec list as Cannondale's
  <strong class="name"> / <div class="desc"> items, the model year in the bike's photo names (C21_C11301M_...).

The archive refuses our cloud machines, so this runs on a PC in two steps:

  1. `python -m brand_scrapers.cannondale_archive fetch <work dir>` lists the archived pages (English sites only, so
     the labels are one language) and downloads one copy per page and capture year, at most one request every
     4 seconds, which the archive accepts. Resumable.
  2. `python -m brand_scrapers.cannondale_archive raw <work dir>` reads them and puts Cannondale's entries in
     data/years/brandsites/raw.json, which `python -m brand_scrapers.brandsites` turns into sheets and lines.

The 2017 - 2019 photos were cannondale.com's own and are gone, so their Wayback copies are saved under
images/_wayback/Cannondale/ and listed in raw["archived_photos"]; the 2020+ photos are on Cannondale's image server
(embed.widencdn.net), which still serves them.
"""
import argparse
import collections
import gzip
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from .common import ROOT

BRAND = "Cannondale"
RAW = os.path.join(ROOT, "data", "years", "brandsites", "raw.json")
UA = {"User-Agent": "bikescaper-archive/1.0 (personal research)"}
GAP = 4.0  # seconds between requests to the archive; faster and it answers 429

# Road and gravel families (cyclocross too: the SuperX and CAADX are sold as gravel bikes as well). Not the
# e-bikes (Neo), the triathlon SuperSlice, kids' bikes or framesets, which have no build to compare.
ROAD = re.compile(r"^(?:supersix|caad|synapse|topstone|systemsix|superx|slate)", re.I)
NOT_ROAD = re.compile(r"\b(?:neo|frameset|frame kit|module|kids?|youth|\d\d[\"”]? wheel)\b", re.I)
ENGLISH = ["en-gb", "en-eu", "en-nl", "en-us", "en-ca", "en-au", "en-ie", "en-de", "en-it", "en-fr", "en-es",
           "en-be", "en-ch", "en-dk", "en-se", "en-fi", "en-no", "en-nz", "en-za", "en-at"]
REGIONS = ["Great%20Britain", "Europe", "International", "USA", "Canada", "Australia"]
CURRENCY = {"€": "EUR", "£": "GBP", "$": "USD", "¥": "JPY", "kr": "SEK", "chf": "CHF"}
LOCALE_CURRENCY = {"en-ca": "CAD", "en-au": "AUD", "en-nz": "NZD", "en-dk": "DKK", "en-no": "NOK", "en-se": "SEK",
                   "en-ch": "CHF", "en-za": "ZAR"}


def get(url, tries=6, state={"last": 0.0}):
    for attempt in range(tries):
        wait = GAP - (time.time() - state["last"])
        if wait > 0:
            time.sleep(wait)
        state["last"] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                return b""
            time.sleep(30 * (attempt + 1) if e.code == 429 else 10)
        except Exception:
            time.sleep(10 * (attempt + 1))
    return None


def cdx(prefix, pattern, out):
    rows, key = [], None
    while True:
        q = {"url": prefix, "matchType": "prefix", "from": "2017", "fl": "timestamp,original",
             "filter": ["statuscode:200", "mimetype:text/html", f"original:{pattern}"], "collapse": "timestamp:6",
             "limit": "20000", "showResumeKey": "true"}
        if key:
            q["resumeKey"] = key
        body = get("https://web.archive.org/cdx/search/cdx?" + urllib.parse.urlencode(q, doseq=True))
        if body is None:
            raise SystemExit(f"CDX failed for {prefix}")
        lines = body.decode("utf-8", "replace").splitlines()
        key = None
        if len(lines) >= 2 and lines[-2] == "":
            key, lines = lines[-1], lines[:-2]
        rows += [line for line in lines if line.strip()]
        if not key:
            break
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(rows) + "\n")


def season(ts):
    """The model year a copy shows: Cannondale brings next year's bikes out in summer, so from August on, that one."""
    return int(ts[:4]) + (1 if int(ts[4:6]) >= 8 else 0)


def wanted(work):
    """One copy per page and season: from the first English site that has it, closest to spring."""
    want, new = [], collections.defaultdict(list)
    for line in open(os.path.join(work, "cdx_all.txt"), encoding="utf-8"):
        parts = line.split()
        if len(parts) < 2:
            continue
        ts, url = parts[0], parts[1]
        path = urllib.parse.urlparse(url).path.lower().rstrip("/")
        m = re.match(r"/(en-[a-z]{2})/bikes/(?:road|gravel|cyclocross|adventure)/[^/]+/[^/]+/([^/]+?)(?:/\d{4})?$", path)
        if not m or ("?" in url and "sku=" not in url.lower()):
            continue
        slug = m.group(2)
        if ROAD.match(slug) and not NOT_ROAD.search(slug.replace("-", " ")):
            new[(slug, str(season(ts)))].append((ts, m.group(1), url))
    for (slug, year), caps in sorted(new.items()):
        ts, _locale, url = min(caps, key=lambda c: ("?" in c[2], ENGLISH.index(c[1]) if c[1] in ENGLISH else 50,
                                                    abs(int(c[0][4:6]) - 4) % 12))
        want.append({"kind": "new", "slug": slug, "cap_year": year, "ts": ts, "url": url})
    ids = collections.defaultdict(list)
    for line in open(os.path.join(work, "cdx_old.txt"), encoding="utf-8"):
        parts = line.split()
        if len(parts) < 2:
            continue
        m, region = re.search(r"Id=([0-9a-f-]{36})", parts[1], re.I), re.search(r"/en/([^/]+)/", parts[1])
        if m and region:
            ids[m.group(1).lower()].append((parts[0], region.group(1), parts[1].replace("&amp;", "&")))
    for guid, caps in sorted(ids.items()):
        ts, _region, url = min(caps, key=lambda c: (REGIONS.index(c[1]) if c[1] in REGIONS else 9, -int(c[0][:8])))
        want.append({"kind": "old", "slug": guid, "cap_year": ts[:4], "ts": ts, "url": url})
    return want


def page_path(work, w):
    return os.path.join(work, "pages", w["kind"], f"{w['slug']}_{w['cap_year']}.html.gz")


def fetch(work):
    os.makedirs(work, exist_ok=True)
    if not os.path.exists(os.path.join(work, "cdx_all.txt")):
        cdx("cannondale.com/", r".*/bikes/(road|gravel|cyclocross|adventure)/.*", os.path.join(work, "cdx_all.txt"))
    if not os.path.exists(os.path.join(work, "cdx_old.txt")):
        cdx("cannondale.com/en/", r".*ProductDetail.*Id=.*", os.path.join(work, "cdx_old.txt"))
    want = wanted(work)
    with open(os.path.join(work, "want.json"), "w", encoding="utf-8") as fh:
        json.dump(want, fh, indent=0)
    for w in want:
        path = page_path(work, w)
        if os.path.exists(path):
            continue
        body = get(f"https://web.archive.org/web/{w['ts']}id_/{w['url']}")
        if body:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with gzip.open(path, "wb") as fh:
                fh.write(body)


# ---------------------------------------------------------------- reading the pages

def text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def most_common(values):
    return collections.Counter(values).most_common(1)[0][0] if values else None


def read(page, kind):
    """{name, specs, model_year, price, currency, photo_url, gallery} from one archived page, or None."""
    title = re.search(r"<title>(.*?)</title>", page, re.S)
    name = re.split(r"\s+\|\s+", text(title.group(1)) if title else "")[0].strip()
    if not name or not ROAD.match(name) or NOT_ROAD.search(name):
        return None
    if kind == "new":
        pairs = re.findall(r'<strong class="name">(.*?)</strong>\s*<div class="desc">(.*?)</div>', page, re.S)
        # This bike's photos: its gallery comes first and carries its model code and year (C21_C11301M_...)
        photos = list(dict.fromkeys(re.findall(
            r'https://embed\.widencdn\.net/img/dorelrl/[a-z0-9]+/\d+px@1x/C\d\d_[^"\'\s<>]+?\.(?:png|jpg)', page)))
        code = re.search(r"/(C\d\d)_(C\w+?)_", photos[0]) if photos else None
        own = [u for u in photos if code and f"/{code.group(1)}_{code.group(2)}_" in u]
        year = 2000 + int(code.group(1)[1:]) if code else None
        side = next((u for u in own if "_PD." in u), own[0] if own else None)
        photo = re.sub(r"/\d+px@1x/(.+)\.png$", r"/1000px@1x/\1.jpg", side) if side else None
        gallery = [re.sub(r"/\d+px@1x/(.+)\.png$", r"/1000px@1x/\1.jpg", u) for u in own if u != side]
    else:
        pairs = re.findall(r'<div class="cell">\s*<h4>(.*?)</h4>\s*<p>(.*?)</p>', page, re.S)
        years = re.findall(r"/MY(\d\d)(?:-Images)?/", page) + re.findall(r"/(20\d\d)%20Geos/", page)
        years = [int(y) if len(y) == 4 else 2000 + int(y) for y in years]
        year = most_common(years)
        images = re.findall(r"(/~/media/Images/Dorel/Products/Bikes/\w+/Variants/\w+/images/\w+\.ashx)\?mw=1000", page)
        images = list(dict.fromkeys(images))
        photo, gallery = (f"https://www.cannondale.com{images[0]}" if images else None), \
            [f"https://www.cannondale.com{u}" for u in images[1:]]
    specs = [{"label": text(a), "value": text(b)} for a, b in pairs if text(a) and text(b)]
    price = currency = None
    m = re.search(r'class="[^"]*\b(?:price|final-price|sale-price)\b[^"]*"[^>]*>\s*([^<]{1,40})<', page)
    if m:
        raw_price = text(m.group(1))
        num = re.search(r"\d[\d.,]*", raw_price)
        sym = next((c for s, c in CURRENCY.items() if s in raw_price.lower()), None)
        if num and sym:
            digits = re.sub(r"[.,](?=\d{3}\b)", "", num.group(0)).replace(",", ".")
            try:
                price, currency = float(digits), sym
            except ValueError:
                pass
    return {"name": name, "specs": specs, "model_year": year, "price": price, "currency": currency,
            "photo_url": photo, "gallery": gallery[:8]}


def entries(work):
    """{name: {year: entry}} for raw.json: per name and model year, the copy with the longest spec list."""
    out = collections.defaultdict(dict)
    want = json.load(open(os.path.join(work, "want.json"), encoding="utf-8"))
    for w in want:
        path = page_path(work, w)
        if not os.path.exists(path):
            continue
        with gzip.open(path, "rb") as fh:
            page = fh.read().decode("utf-8", "replace")
        bike = read(page, w["kind"])
        if not bike or len(bike["specs"]) < 6:
            continue
        year, source = bike["model_year"], "page"
        if not year:
            year, source = season(w["ts"]), "capture_date_guess"
        elif w["kind"] == "new" and season(w["ts"]) > year:
            # Cannondale kept a build's first photos for as long as it sold it unchanged (the 2021 CAAD Optimo 1's
            # are still on its 2025 page): a later copy is that later season's bike.
            year, source = season(w["ts"]), "capture_date_guess"
        if year < 2018:
            continue
        locale = re.search(r"/(en-[a-z]{2})/", w["url"])
        currency = bike["currency"]
        if currency == "USD" and locale and locale.group(1) in LOCALE_CURRENCY:
            currency = LOCALE_CURRENCY[locale.group(1)]
        entry = {"archived_url": f"https://web.archive.org/web/{w['ts']}/{w['url']}", "original_url": w["url"],
                 "wayback_timestamp": w["ts"], "model_year": year, "model_year_source": source,
                 "price": bike["price"], "currency": currency, "weight": None, "frame_sizes": [],
                 "photo_url": bike["photo_url"], "photo_live": None, "specs": bike["specs"],
                 "gallery": bike["gallery"], "gallery_live": []}
        kept = out[bike["name"]].get(str(year))
        if kept and (len(kept["specs"]), kept["currency"] == "EUR") >= (len(entry["specs"]), currency == "EUR"):
            continue
        out[bike["name"]][str(year)] = entry
    return out


def live(url, cache):
    """Whether the image server still serves the photo."""
    if url not in cache:
        try:
            req = urllib.request.Request(url, headers=UA, method="GET")
            with urllib.request.urlopen(req, timeout=60) as r:
                cache[url] = r.status == 200 and r.headers.get_content_type().startswith("image/")
        except Exception:
            cache[url] = False
    return cache[url]


def save_archived(url, ts, saved):
    """The Wayback copy of a photo cannondale.com no longer serves, under images/_wayback/Cannondale/."""
    if url in saved:
        return True
    name = re.sub(r"[^\w.-]", "_", urllib.parse.urlparse(url).path.split("/Bikes/")[-1]).strip("_")
    rel = f"_wayback/{BRAND}/{os.path.splitext(name)[0]}.jpg"
    target = os.path.join(ROOT, "images", rel)
    if not os.path.exists(target):
        body = get(f"https://web.archive.org/web/{ts}im_/{url}?mw=1000")
        if not body or body[:3] != b"\xff\xd8\xff" and body[:4] != b"\x89PNG":
            return False
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if body[:4] == b"\x89PNG":
            from io import BytesIO
            from PIL import Image
            image = Image.open(BytesIO(body))
            image.convert("RGB").save(target, "JPEG", quality=88)
        else:
            with open(target, "wb") as fh:
                fh.write(body)
    saved[url] = rel
    return True


def write_raw(work, raw_path=RAW, photos=True):
    with open(raw_path, encoding="utf-8") as fh:
        raw = json.load(fh)
    models = entries(work)
    saved = raw.setdefault("archived_photos", {})
    cache = {}
    if photos:
        for years in models.values():
            for entry in years.values():
                urls = [entry["photo_url"]] + entry["gallery"] if entry["photo_url"] else []
                if "widencdn" in (entry["photo_url"] or ""):
                    status = [live(u, cache) for u in urls]
                else:  # cannondale.com's own, gone: the archive's copy
                    status = [save_archived(u, entry["wayback_timestamp"], saved) for u in urls[:3]] + [False] * len(urls[3:])
                if urls:
                    entry["photo_live"], entry["gallery_live"] = status[0], status[1:]
    raw.setdefault("models", {})[BRAND] = {name: dict(sorted(years.items())) for name, years in sorted(models.items())}
    raw["checked_on"] = date.today().isoformat()
    with open(raw_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(raw, indent=3, separators=(",", " : "), sort_keys=True, ensure_ascii=False) + "\n")
    print(f"{BRAND}: {len(models)} bikes, {sum(len(y) for y in models.values())} model years")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=["fetch", "raw"])
    parser.add_argument("work", help="folder for the archive lists and pages")
    parser.add_argument("--raw", default=RAW)
    parser.add_argument("--no-photos", action="store_true")
    args = parser.parse_args(argv)
    if args.step == "fetch":
        fetch(args.work)
    else:
        write_raw(args.work, args.raw, not args.no_photos)


if __name__ == "__main__":
    sys.exit(main())
