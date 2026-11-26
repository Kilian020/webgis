import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# GDAL/PROJ-paden zetten als de omgeving niet geactiveerd is (voorkomt de GDAL_DATA-waarschuwing)
_share = Path(sys.prefix) / "Library" / "share"
if (_share / "gdal").exists():
    os.environ.setdefault("GDAL_DATA", str(_share / "gdal"))
if (_share / "proj").exists():
    os.environ.setdefault("PROJ_DATA", str(_share / "proj"))

import geopandas as gpd
import numpy as np
import rasterio
import requests
from shapely.geometry import box

WCS_URL = "https://service.pdok.nl/rws/ahn/wcs/v1_0"
WFS_URL = "https://service.pdok.nl/kadaster/bestuurlijkegebieden/wfs/v1_0"

TILE = 1000        # meter
PIXELS = 2000      # 1000 m / 0,5 m

# Testinstellingen:
TEST_TEGEL = (120000, 487000)   # centrum Amsterdam; zet op None voor de normale run
MAX_TEGELS = None               # bijv. 3 voor een kleine test, None voor alle tegels

OUT = Path(__file__).resolve().parents[3] / "gis" / "data" / "ahn"   # werk/gis/data/ahn
for sub in ("dsm", "dtm", "ndsm"):
    (OUT / sub).mkdir(parents=True, exist_ok=True)


def gemeentegrens(naam="Amsterdam"):
    # Het cql_filter van de service wordt genegeerd, dus filteren we zelf in Python
    url = (f"{WFS_URL}?service=WFS&version=2.0.0&request=GetFeature"
           "&typeName=bestuurlijkegebieden:Gemeentegebied"
           "&outputFormat=json&srsName=EPSG:28992&count=1000")
    gdf = gpd.read_file(url).to_crs(28992)
    sel = gdf[gdf["naam"] == naam]
    if len(sel) != 1:
        raise ValueError(f"Verwacht 1 gemeente '{naam}', kreeg {len(sel)}")
    minx, miny, maxx, maxy = sel.total_bounds
    # Controle alleen voor Amsterdam; pas aan of haal weg voor een andere gemeente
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


def pad(sub, x, y):
    """Eén plek voor de bestandsnaam: bepaalt hoe tegels heten."""
    return OUT / sub / f"{x}_{y}_{sub}.tif"

def download(coverage, x, y, pad):
    pad = Path(pad)
    if pad.exists():
        return
    params = dict(SERVICE="WCS", VERSION="1.0.0", REQUEST="GetCoverage",
                  FORMAT="GEOTIFF", COVERAGE=coverage,
                  BBOX=f"{x},{y},{x+TILE},{y+TILE}",
                  CRS="EPSG:28992", RESPONSE_CRS="EPSG:28992",
                  WIDTH=PIXELS, HEIGHT=PIXELS)
    r = requests.get(WCS_URL, params=params, timeout=180)
    r.raise_for_status()
    if "xml" in r.headers.get("Content-Type", ""):   # service-fout zit in XML
        raise RuntimeError(r.text[:300])
    pad.write_bytes(r.content)


def lees(pad):
    """Lees een raster en maskeer nodata en onrealistische waarden."""
    with rasterio.open(pad) as src:
        a = src.read(1)
        profile = src.profile
    a = np.ma.masked_invalid(a)
    a = np.ma.masked_outside(a, -50, 500)   # AHN-hoogtes in NL liggen hier ruim binnen
    return a, profile


def maak_ndsm(x, y):
    ndsm_p = pad("ndsm", x, y)
    if ndsm_p.exists():
        return
    dsm, profile = lees(pad("dsm", x, y))
    dtm, _ = lees(pad("dtm", x, y))
    ndsm = (dsm - dtm).clip(0, None).astype("float32").filled(-9999)
    profile.update(dtype="float32", nodata=-9999, compress="deflate")
    with rasterio.open(ndsm_p, "w", **profile) as dst:
        dst.write(ndsm, 1)


def verwerk(xy):
    x, y = xy
    download("dsm_05m", x, y, pad("dsm", x, y))
    download("dtm_05m", x, y, pad("dtm", x, y))
    maak_ndsm(x, y)
    return xy


if __name__ == "__main__":
    lijst = list(tegels(gemeentegrens()))
    print(f"{len(lijst)} tegels in totaal")
    if TEST_TEGEL:
        lijst = [TEST_TEGEL]
        print("Testmodus: alleen tegel", TEST_TEGEL)
    elif MAX_TEGELS:
        lijst = lijst[:MAX_TEGELS]
        print(f"Testmodus: eerste {len(lijst)} tegels")
    with ThreadPoolExecutor(max_workers=4) as ex:   # niet te agressief richting PDOK
        for i, xy in enumerate(ex.map(verwerk, lijst), 1):
            print(i, "klaar", xy)
    print("Klaar. Bestanden staan in", OUT)