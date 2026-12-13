from brand_scrapers import cannondale_archive as ca
from brand_scrapers.brandsites import specs_of

NEW = """<html><head><title>CAAD Optimo 1 | Race Bikes | Cannondale</title></head><body>
<img src="https://embed.widencdn.net/img/dorelrl/6fvcvklv1x/2000px@1x/C21_C14101M_CAAD_Optimo_1_CRD_PD.png" />
<img src="https://embed.widencdn.net/img/dorelrl/abcdefghij/2000px@1x/C21_C14101M_CAAD_Optimo_1_CRD_3Q.png" />
<img src="https://embed.widencdn.net/img/dorelrl/zzzzzzzzzz/2000px@1x/C22_C11302M_SuperSix_EVO_PD.png" />
<span class="price">&#163;1,200</span>
""" + "".join(f'<strong class="name">{a}</strong>\n<div class="desc">\n {b}\n</div>' for a, b in [
    ("Frame", "SmartForm C3 Alloy"), ("Fork", "Carbon blades"), ("Crank", "FSA Tempo, 50/34"),
    ("Rear Cogs", "Shimano 105, 11-32, 11-speed"), ("Rear Derailleur", "Shimano 105"),
    ("Shifters", "Shimano 105"), ("Grips", "Cannondale Bar Tape"), ("Saddle", "Cannondale Stage 3")]) + "</body></html>"

OLD = """<html><head><title>
 CAAD12 105 | Cannondale Bicycles
</title></head><body>
<img src='/~/media/Images/Dorel/Cannondale/Global/MY19/CAAD12/Feature.ashx' />
<img src='/~/media/Images/Dorel/Cannondale/Common/Geo%20Images/2019%20Geos/MY19_GEO_CAAD12.ashx' />
<img src="/~/media/Images/Dorel/Products/Bikes/C11159M/Variants/C11159M10/images/abcdef.ashx?mw=1000" />
""" + "".join(f'<div class="cell">\n<h4>{a}</h4>\n<p>\n {b}\n</p>\n</div>' for a, b in [
    ("Frame", "CAAD12, SmartForm C1 Alloy"), ("Fork", "BallisTec Carbon"), ("Crank", "Cannondale Si"),
    ("Rear Cogs", "Shimano 105, 11-28"), ("Rear Derailleur", "Shimano 105"), ("Shifters", "Shimano 105"),
    ("Brakes", "Shimano 105")]) + "</body></html>"


def test_the_2020_layout_gives_name_year_specs_price_and_own_photos():
    bike = ca.read(NEW, "new")
    assert bike["name"] == "CAAD Optimo 1"
    assert bike["model_year"] == 2021
    assert (bike["price"], bike["currency"]) == (1200.0, "GBP")
    assert bike["photo_url"].endswith("/1000px@1x/C21_C14101M_CAAD_Optimo_1_CRD_PD.jpg")
    assert len(bike["gallery"]) == 1 and "SuperSix" not in bike["gallery"][0]  # another bike's photo isn't its
    specs = specs_of(bike["specs"])
    assert specs["Cassette"].startswith("Shimano 105, 11-32")
    assert specs["Stuurlint"] == "Cannondale Bar Tape"


def test_the_2017_2019_layout_dates_the_page_by_its_image_folders():
    bike = ca.read(OLD, "old")
    assert bike["name"] == "CAAD12 105"
    assert bike["model_year"] == 2019
    assert bike["photo_url"] == ("https://www.cannondale.com/~/media/Images/Dorel/Products/Bikes/C11159M/Variants/"
                                 "C11159M10/images/abcdef.ashx")
    assert len(bike["specs"]) == 7


def test_mountain_bikes_and_e_bikes_are_left_out():
    assert ca.read(OLD.replace("CAAD12 105", "Jekyll 29 3"), "old") is None
    assert ca.read(NEW.replace("CAAD Optimo 1 |", "Synapse NEO 2 |"), "new") is None


def test_a_build_sold_unchanged_is_dated_by_the_season_of_the_copy(tmp_path):
    import gzip
    import json
    want = [{"kind": "new", "slug": "caad-optimo-1", "cap_year": "2021", "ts": "20210415000000", "url": "u21"},
            {"kind": "new", "slug": "caad-optimo-1", "cap_year": "2024", "ts": "20230901000000", "url": "u24"}]
    (tmp_path / "want.json").write_text(json.dumps(want))
    for w in want:
        path = tmp_path / "pages" / "new" / f"{w['slug']}_{w['cap_year']}.html.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wb") as fh:
            fh.write(NEW.encode())
    years = ca.entries(str(tmp_path))["CAAD Optimo 1"]
    assert years["2021"]["model_year_source"] == "page"
    assert years["2024"]["model_year_source"] == "capture_date_guess"  # the 2021 photos on its 2024 page


def test_season_turns_in_august():
    assert ca.season("20210731000000") == 2021
    assert ca.season("20210801000000") == 2022
