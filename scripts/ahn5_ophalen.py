import math
import os
import sys
from pathlib import Path

# GDAL/PROJ-paden zetten als de omgeving niet geactiveerd is
_share = Path(sys.prefix) / "Library" / "share"
if (_share / "gdal").exists():
    os.environ.setdefault("GDAL_DATA", str(_share / "gdal"))
if (_share / "proj").exists():
    os.environ.setdefault("PROJ_DATA", str(_share / "proj"))

import geopandas as gpd
import numpy as np
import rasterio
import requests
from rasterio.merge import merge
from shapely import union_all
from shapely.geometry import box

WFS_GEMEENTE = "https://service.pdok.nl/kadaster/bestuurlijkegebieden/wfs/v1_0"
# Kaartbladindex AHN5 (Ellipsis Drive). Het laag-ID kan veranderen als de index wordt vervangen.
AHN5_WFS = "https://api.ellipsis-drive.com/v3/ogc/wfs/65945b69-81df-4270-97f0-f029033154c1"
AHN5_LAAG = "layerId_01170035-93d3-4a38-b04c-8e7be7a7ca78"

TILE = 1000        # meter
NODATA = -9999

# Testinstellingen
TEST_TEGEL = (120000, 487000)   # centrum Amsterdam; zet op None voor de normale run
MAX_TEGELS = None               # bijv. 3 voor een kleine test

KOLOM = {"dsm": "Oppervlaktemodel (DSM) ½m", "dtm": "Maaiveldmodel (DTM) ½m"}

OUT = Path(__file__).resolve().parents[3] / "gis" / "data" / "ahn5"   # werk/gis/data/ahn5
BLADEN = OUT / "kaartbladen"
for sub in ("kaartbladen", "dsm", "dtm", "ndsm"):
    (OUT / sub).mkdir(parents=True, exist_ok=True)


def pad(sub, x, y):
    """Eén plek voor de bestandsnaam van een tegel."""
    return OUT / sub / f"{x}_{y}_{sub}.tif"


def gemeentegrens(naam="Amsterdam"):
    url = (f"{WFS_GEMEENTE}?service=WFS&version=2.0.0&request=GetFeature"
           "&typeName=bestuurlijkegebieden:Gemeentegebied"
           "&outputFormat=json&srsName=EPSG:28992&count=1000")
    gdf = gpd.read_file(url).to_crs(28992)
    sel = gdf[gdf["naam"] == naam]
    if len(sel) != 1:
        raise ValueError(f"Verwacht 1 gemeente '{naam}', kreeg {len(sel)}")
    minx, miny, maxx, maxy = sel.total_bounds
    if not (100_000 < minx and maxx < 140_000 and 470_000 < miny and maxy < 500_000):
        raise ValueError(f"Gemeentegrens ligt niet bij Amsterdam: {sel.total_bounds}")
    print("Gemeentegrens bounds:", sel.total_bounds)
    return sel.union_all()


def tegels(geom, size=TILE):
    minx, miny, maxx, maxy = geom.bounds
    x0, y0 = math.floor(minx / size) * size, math.floor(miny / size) * size
    for x in range(x0, int(maxx) + 1, size):
        for y in range(y0, int(maxy) + 1, size):
            if box(x, y, x + size, y + size).intersects(geom):
                yield x, y


def kaartbladen_ahn5():
    """Kaartbladindex AHN5 met downloadlinks, in RD New."""
    features, start = [], 0
    while True:
        r = requests.get(AHN5_WFS, params=dict(
            service="WFS", version="2.0.0", request="GetFeature",
            typeNames=AHN5_LAAG, outputFormat="application/json",
            srsName="urn:ogc:def:crs:EPSG::28992", count=1000, startIndex=start), timeout=120)
        r.raise_for_status()
        deel = r.json()["features"]
        features += deel
        if len(deel) < 1000:
            break
        start += 1000
    # De service levert graden (EPSG:4326), ondanks srsName
    return gpd.GeoDataFrame.from_features(features, crs=4326).to_crs(28992)


def bestandsnaam(url):
    return url.rsplit("/", 1)[-1]


def blad_pad(rij, soort):
    return BLADEN / bestandsnaam(rij[KOLOM[soort]])


def download_blad(url, doel):
    doel = Path(doel)
    if doel.exists():
        return
    tmp = doel.with_suffix(".part")
    print(f"Downloaden: {doel.name} ...", flush=True)
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        gedaan = 0
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1024 * 1024):
                f.write(chunk)
                gedaan += len(chunk)
    tmp.replace(doel)
    print(f"  klaar, {gedaan / 1e6:.0f} MB")


def knip_tegel(soort, x, y, nodig):
    """Knip een 1 km-tegel uit de lokale kaartbladen (ook over bladgrenzen heen)."""
    doel = pad(soort, x, y)
    if doel.exists():
        return
    bbox = box(x, y, x + TILE, y + TILE)
    rijen = nodig[nodig.intersection(bbox).area > 1]
    if rijen.empty:
        raise FileNotFoundError(f"Geen kaartblad voor tegel {x},{y}")
    bronnen = [rasterio.open(blad_pad(r, soort)) for _, r in rijen.iterrows()]
    try:
        data, transform = merge(bronnen, bounds=(x, y, x + TILE, y + TILE),
                                res=0.5, nodata=NODATA, dtype="float32")
        crs = bronnen[0].crs or "EPSG:28992"
    finally:
        for s in bronnen:
            s.close()
    with rasterio.open(doel, "w", driver="GTiff", height=data.shape[1], width=data.shape[2],
                       count=1, dtype="float32", crs=crs, transform=transform,
                       nodata=NODATA, compress="deflate") as dst:
        dst.write(data[0], 1)


def lees(p):
    """Lees een raster en maskeer nodata en onrealistische waarden."""
    with rasterio.open(p) as src:
        a = src.read(1)
        profile = src.profile
    a = np.ma.masked_invalid(a)
    a = np.ma.masked_outside(a, -50, 500)
    return a, profile


def maak_ndsm(x, y):
    ndsm_p = pad("ndsm", x, y)
    if ndsm_p.exists():
        return
    dsm, profile = lees(pad("dsm", x, y))
    dtm, _ = lees(pad("dtm", x, y))
    ndsm = (dsm - dtm).clip(0, None).astype("float32").filled(NODATA)
    profile.update(dtype="float32", nodata=NODATA, compress="deflate")
    with rasterio.open(ndsm_p, "w", **profile) as dst:
        dst.write(ndsm, 1)


if __name__ == "__main__":
    grens = gemeentegrens()
    lijst = list(tegels(grens))
    print(f"{len(lijst)} tegels in totaal")
    if TEST_TEGEL:
        lijst = [TEST_TEGEL]
        print("Testmodus: alleen tegel", TEST_TEGEL)
    elif MAX_TEGELS:
        lijst = lijst[:MAX_TEGELS]
        print(f"Testmodus: eerste {len(lijst)} tegels")

    # Welke kaartbladen raken de te verwerken tegels?
    bladen = kaartbladen_ahn5()
    gebied = union_all([box(x, y, x + TILE, y + TILE) for x, y in lijst])
    nodig = bladen[bladen.intersection(gebied).area > 1].copy()
    print(f"{len(nodig)} kaartbladen nodig: {', '.join(sorted(nodig['AHN']))}")

    jaren = sorted({bestandsnaam(u)[:4] for k in KOLOM.values() for u in nodig[k]})
    print("Jaargang volgens bestandsnamen:", jaren)
    if len(jaren) != 1:
        print("LET OP: meerdere jaargangen, dus geen eenduidige vlucht voor dit gebied")

    # Kaartbladen downloaden (grote bestanden, dus achter elkaar)
    for _, rij in nodig.iterrows():
        for soort, kol in KOLOM.items():
            download_blad(rij[kol], blad_pad(rij, soort))

    # Tegels knippen en nDSM berekenen
    for i, (x, y) in enumerate(lijst, 1):
        print(f"Tegel {x},{y}: DSM knippen ...", flush=True)
        knip_tegel("dsm", x, y, nodig)
        print("  DTM knippen ...", flush=True)
        knip_tegel("dtm", x, y, nodig)
        print("  nDSM berekenen ...", flush=True)
        maak_ndsm(x, y)
        print("  klaar", flush=True)
    print("Klaar. Bestanden staan in", OUT)