# Bikecheck prototype

A first working version of the Bikecheck site: paste a second-hand bike ad and get a
check report on age, specs, size and value, matched against the road and gravel catalogue
that bikescaper collected from the brands' own sites: Trek and Canyon in July and August 2025,
Specialized, Giant, Cannondale, Cube, Factor, Scott and Orbea in October 2026, Lapierre, Bianchi and BMC
in November 2026.

## Run it

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r webapp/requirements.txt
python -m webapp.seed                 # loads data/<Brand>/ into instance/bikecompare.sqlite3
flask --app webapp.app run --debug    # http://127.0.0.1:5000
python -m pytest tests                # tests
```

Set `BIKECOMPARE_DB` to use a different database file.

## Run it in Docker (e.g. on a UGREEN NAS)

```bash
docker compose up -d --build          # http://<host>:8280
```

**On a UGREEN NAS (UGOS Pro), easiest:** open the Docker app, go to Project > Create, paste the
contents of `nas/docker-compose.yml` and deploy. That file needs nothing next to it: on every
start the container downloads the latest `main` from GitHub, and while it runs it checks every 30
seconds for a new commit and switches to it without stopping the site (`nas/autoupdate.py`), so a
merge to `main` is live on the NAS within a minute or two with nothing else to do. The check is one
small request to GitHub's git server (like `git ls-remote`), not the API, so it doesn't run into
GitHub's limit of 60 API requests an hour. Set `CHECK_SECONDS` to change how often, or
`UPDATE_MINUTES: "0"` to turn it off. A commit that fails to start is skipped.

The root `docker-compose.yml` instead builds from a full copy of this repo, so the whole repo
folder has to be on the NAS (Project > Create pointed at that folder, or
`docker compose up -d --build` over SSH).

The catalogue is loaded on first start; later starts only re-pick the model photos. Saved checks live in the `bikecompare-data` volume, so
they survive restarts and rebuilds. To reload the catalogue after new scrapes:
`docker compose exec bikecompare python -m webapp.seed`. To make every stored check report run again (the same as "Run every check again" on /admin):
`sudo docker exec bikecompare python -m webapp.stored_checks`. Over SSH on the NAS, run these through
`docker` like this: the NAS itself has no `python`, only the container does. To change the port, edit `8280` in
`docker-compose.yml`. The image is about 500 MB because it includes the bike photos.

## What's in it

| Page | Path | Notes |
|---|---|---|
| Home / check a listing | `/` | Paste the ad's title and text, asking price, place and your height. The ad itself is never fetched. |
| Check report | `/check/<id>` | Model match (with "change match"), age, spec comparison, size fit, value estimate, questions for the seller. |
| Selling | `/sell` | For sellers, a wizard in five steps: the photos to take (outlines in `webapp/static/photo-guide/`; the seller's own photos stay in their browser), the draft ad (or its link), what's missing, the asking price, and a new title and description to copy with the photos in upload order, plus the verdicts a buyer's check will show. Drafts are never saved. |
| Photo review (not built) | `/sell/photo-review/interest` | The Selling page offers a paid photo review (€5 for 10 photos) that doesn't exist yet, to measure interest. Clicks and emails go in `photo_review_interest`; this unlinked page shows the counts. |
| Listings | `/listings` | Every checked ad, one per ad, as cards or as a table (`?view=table`), with a small map of the towns beside them on a wide screen (`webapp/static/side-map.js`). `/checks` redirects to the table. |
| Listings map | `/listings/map` | The big map, opened from the listings (the small map, or the Map button on a phone): every checked ad on a dot map of the Netherlands and Belgium (shapes in `webapp/static/benelux.json` from Natural Earth, rebuilt with `tools/build_benelux.py`), one pin per town, with the ads listed per town beside it. Towns are looked up offline in `webapp/places.json` (GeoNames, rebuilt with `tools/build_places.py`). A town's name on cards, checks and reports links here with that town selected. |
| Models | `/models`, `/models/<slug>` | The seeded catalogue with spec sheets. |
| Size finder | `/size` | Height to frame size per model line (builds sharing a frame are grouped), from `webapp/size_charts.json`; brand chart when a model has none. |
| Value estimator | `/value` | Fair price from new price, model year and condition. |
| How it works | `/how-it-works` | Method, data sources and limits. |
| Blog | `/blog`, `/blog/<slug>` | Articles in four categories (market data, buying guides, model deep-dives, seasonal), one Markdown file per article and language in `webapp/blog/` (`<slug>.nl.md`, `<slug>.en.md`; header and Markdown subset in `webapp/blog.py`). An article dated in the future stays hidden until that day. |

The site is in Dutch and English. It follows the browser's language (Dutch when unsure), and the
NL/EN switch in the header changes it and remembers the choice in a cookie. Texts live in
`webapp/i18n.py`: English is the key, with the Dutch translation next to it.

## Sponsored offers (affiliate links)

The home page has three sponsored slots: a card in the Net gecheckt row (third, after two real
checks), a banner below that row, and a side offer in the right margin on screens 1600px and wider.
They're filled from `webapp/sponsored.json`, read on every page view. To switch an offer on, sign up
as a publisher with Daisycon, TradeTracker or Awin, get the advertiser's affiliate link and paste it
as `url` (https only). Until then an offer shows as a mock-up whose button goes nowhere; delete
an offer from the file to take it off the site. Put any
image under `webapp/static/` (e.g. `sponsored/insurance.jpg`) and name it in `image`; without one
the orange bikes show.

We only link out: no advertiser scripts, pixels or images from their servers. That keeps the site
free of tracking cookies, so no cookie banner is needed. The slots say "Gesponsord", never
"Advertentie", because on this site that word means a Marktplaats listing.

Code: `webapp/checks.py` reads the seller's claims and runs the checks, `webapp/reference.py` holds
hand-entered reference data (brands, Trek generation years, generic size charts, groupsets),
`webapp/seed.py` loads the scraped JSON.

## Brands

Trek and Canyon come from their own scrapers (`trek_bikes_scraper.py`, `canyon_bikes_scraper.py`).
Specialized, Giant, Cannondale, Cube, Factor, Scott, Orbea, Lapierre, Bianchi and BMC come from `brand_scrapers/`, one adapter per
brand; refresh them with `python -m brand_scrapers` (or name brands: `python -m brand_scrapers
giant cube`). It writes a new snapshot to `data/<Brand>/` and one photo per model and one per
colour to `images/<Brand>/`, and the seed picks the newest snapshot. `python -m
brand_scrapers.colour_photos` adds the colour photos to the newest snapshots without collecting
the rest again (Scott from `data/Scott/scott_gallery.json`; Orbea only from a home PC). `python -m
brand_scrapers.galleries <brands>` saves each current model's other angles (close-ups, front, rear) to
`images/<Brand>/gallery/` for every brand but Bianchi and Wilier, which show one photo per colour (Orbea again only
from a home PC; Ridley's are the frame's photo shoot, Factor's come from its family pages). On the NAS the catalogue reloads by
itself on the next start when a new snapshot is in `main`.

Only road, gravel, cyclocross and time trial bikes are collected, like the Trek and Canyon data.
Factor has no Dutch site, so its prices come from the EU store; Lapierre's come from its Belgian store and
Bianchi's are its euro list prices from bianchi.com/en. Bianchi and BMC list earlier model years in their own
stores (Bianchi sells a build for several seasons, BMC keeps a Bike Archive back to 2016), so `python -m
brand_scrapers bianchi bmc` also writes those years to `data/years/site/` and the lines BMC no longer sells to
`data/years/archived/`. Scott and Orbea block requests
from servers and headless browsers (Imperva and Cloudflare), so `brand_scrapers/browser.py` opens a
visible Chrome window through Playwright: run `python -m brand_scrapers scott orbea` on a home PC
with `pip install playwright`. Their rider heights come from the brands' general size guides.
See `docs/scraper-plan.md`.

## Known limits

- Nothing from before 2018 (`FIRST_YEAR` in `webapp/reference.py`): the seed leaves out older bikes, spec sheets and
  list prices (and `python -m webapp.seed --if-empty` takes them out of a database loaded earlier), and we keep no
  checks of bikes from before 2018. A new one isn't saved: the page says we have no data for that year. A check saved
  earlier is deleted, with its photos, the first time a page finds it (`checks.too_old`, `webapp/stored_checks.py`).
  The year is the one the report goes by; a guess counts only when every year it allows is that old, and a purchase
  year when it's 2016 or earlier. The daily pass takes the next ad instead.
- Model years exist only for a few Trek generations, entered by hand.
- The spec sheet has a tab per year from 2020. Earlier years come from `data/years/<Brand>.json`
  (spec sheets read from Wayback Machine copies of the brand's NL site); a brand without that file
  shows only the year of our own scrape, and the other tabs say the archive wasn't searched yet.
- The catalogue photo on a check shows the colour the ad names (title, a "kleur:" line, or "zwarte racefiets"), matched to the brand's colour names (`webapp/colour_match.py`); without a colour in the text it shows the model's first colour. Trek's colours aren't collected per model, and Orbea's colour photos wait for a run from a home PC.
- The age check also estimates the model year from the ad's details: groupset generation, a named frame generation, rim brakes and a named colourway we have a dated photo of (`GROUPSET_YEARS` in `webapp/reference.py`). The ad's photos aren't read: without a vision model their colours are mostly the background.
- Rider heights per model come from Trek, Canyon, Cannondale and BMC; Specialized, Giant, Cube, Factor and Bianchi only publish sizes and geometry per model, so their heights come from the brand size guide. Lapierre publishes no rider heights, so its bikes use the generic chart. Refresh with `python -m brand_scrapers.sizing`.
- The value is a simple age and condition curve; comparable ads aren't used.
- Only the 2025 catalogue is covered, so older generations can't be matched yet.
