"""
bomen_amsterdam.py  -  stap 1: AHN5-lagen voor alle tegels van 1 x 1 km op een 0,5 m-raster

Per tegel, met een rand van 50 m uit de buren (zodat DTM-gaten ook bij de tegelrand goed worden opgevuld):
  ndsm_gevuld  hoogte boven het (opgevulde) maaiveld, ook boven gebouwen en water
  dtm_gat      1 = hier ontbrak de DTM (gebouw, water, brug, auto)
Volgende stappen (NDVI, verschuiving, klassen): nieuwe functie + een regel in LAGEN en in verwerk_tegel().
"""
import math
import os
import sys
from pathlib import Path
import io

# DLL-mappen van de conda-omgeving op het zoekpad, ook als de omgeving niet is geactiveerd
_env = Path(sys.prefix)
for _map in (_env / "Library" / "bin", _env / "Library" / "mingw-w64" / "bin",
             _env / "Library" / "usr" / "bin", _env / "Scripts"):
    if _map.exists():
        os.environ["PATH"] = str(_map) + os.pathsep + os.environ["PATH"]
        os.add_dll_directory(str(_map))
_share = _env / "Library" / "share"
if (_share / "gdal").exists():
    os.environ.setdefault("GDAL_DATA", str(_share / "gdal"))
if (_share / "proj").exists():
    os.environ.setdefault("PROJ_DATA", str(_share / "proj"))

import geopandas as gpd
import numpy as np
import rasterio
import requests
from rasterio.fill import fillnodata
from rasterio.transform import from_origin
from rasterio.windows import Window
from shapely import union_all
from shapely.geometry import box

# ---------------------------------------------------------------- instellingen
TILE = 1000                       # m, tegelgrootte
OUT_RES = 0.5                     # m, raster van alle lagen (gelijk aan AHN 0,5 m)
NODATA = -9999
ZOEKAFSTAND = 100                 # cellen (= 50 m): maximale afstand waarover DTM-gaten worden opgevuld
RAND = ZOEKAFSTAND * OUT_RES      # m, rand uit de buurtegels (gelijk aan de zoekafstand)

TEST_TEGELS = None                # [(120000, 487000), (118000, 485000)]    # None = alle tegels van Amsterdam
MAX_TEGELS = None                 # bijv. 10 om eerst de looptijd te meten (alleen als TEST_TEGELS None is)

WFS_GEMEENTE = "https://service.pdok.nl/kadaster/bestuurlijkegebieden/wfs/v1_0"
# Kaartbladindex AHN5 (Ellipsis Drive). Het laag-ID kan veranderen als de index wordt vervangen.
AHN5_WFS = "https://api.ellipsis-drive.com/v3/ogc/wfs/65945b69-81df-4270-97f0-f029033154c1"
AHN5_LAAG = "layerId_01170035-93d3-4a38-b04c-8e7be7a7ca78"
KOLOM = {"dsm": "Oppervlaktemodel (DSM) ½m", "dtm": "Maaiveldmodel (DTM) ½m"}

# --------------------------------------------------------------------- mappen
DATA = Path(__file__).resolve().parents[3] / "gis" / "data"      # werk/gis/data
AHN5_MAP = DATA / "ahn5"
BLADEN = AHN5_MAP / "kaartbladen"
GRENS = DATA / "gemeentegrens_amsterdam.gpkg"

# Eén plek waar elke laag zijn map heeft. Een nieuwe laag? Voeg hier een regel toe.
LAGEN = {
    "ndsm_gevuld": AHN5_MAP / "ndsm_gevuld",
    "dtm_gat": AHN5_MAP / "dtm_gat",
}
for _m in [BLADEN, *LAGEN.values()]:
    _m.mkdir(parents=True, exist_ok=True)


def pad(laag, x, y):
    """Eén plek voor de bestandsnaam van een tegel: {x}_{y}_{laag}.tif"""
    return LAGEN[laag] / f"{x}_{y}_{laag}.tif"


def klaar(x, y):
    return pad("ndsm_gevuld", x, y).exists() and pad("dtm_gat", x, y).exists()


def schrijf(doel, a, transform, nodata):
    """Schrijf één tegel als GeoTIFF (RD New)."""
    with rasterio.open(doel, "w", driver="GTiff", height=a.shape[0], width=a.shape[1], count=1,
                       dtype=str(a.dtype), crs="EPSG:28992", transform=transform,
                       nodata=nodata, compress="deflate") as dst:
        dst.write(a, 1)


# ------------------------------------------------------------- tegelindeling
def gemeentegrens(naam="Amsterdam"):
    """Gemeentegrens van Amsterdam. De eerste keer van PDOK, daarna uit een lokaal bestand."""
    if GRENS.exists():
        return gpd.read_file(GRENS).union_all()
    r = requests.get(WFS_GEMEENTE, params=dict(
        service="WFS", version="2.0.0", request="GetFeature",
        typeName="bestuurlijkegebieden:Gemeentegebied", outputFormat="application/json",
        srsName="EPSG:28992", count=1000), timeout=180)
    r.raise_for_status()
    try:
        gdf = gpd.read_file(io.BytesIO(r.content)).to_crs(28992)
    except Exception as e:
        raise RuntimeError(f"Geen geldige GeoJSON van de WFS (status {r.status_code}, "
                           f"{r.headers.get('Content-Type')}, {len(r.content)} bytes). "
                           f"Begin van het antwoord: {r.text[:300]!r}") from e
    sel = gdf[gdf["naam"] == naam]
    if len(sel) != 1:
        raise ValueError(f"Verwacht 1 gemeente '{naam}', kreeg {len(sel)}")
    minx, miny, maxx, maxy = sel.total_bounds
    if not (100_000 < minx and maxx < 140_000 and 470_000 < miny and maxy < 500_000):
        raise ValueError(f"Gemeentegrens ligt niet bij Amsterdam: {sel.total_bounds}")
    sel.to_file(GRENS, driver="GPKG")
    return sel.union_all()


def tegels(geom, size=TILE):
    minx, miny, maxx, maxy = geom.bounds
    x0, y0 = math.floor(minx / size) * size, math.floor(miny / size) * size
    for x in range(x0, int(maxx) + 1, size):
        for y in range(y0, int(maxy) + 1, size):
            if box(x, y, x + size, y + size).intersects(geom):
                yield x, y


def kies_tegels():
    if TEST_TEGELS:
        print("Testmodus: tegels", TEST_TEGELS)
        return TEST_TEGELS
    lijst = list(tegels(gemeentegrens()))
    print(f"{len(lijst)} tegels in totaal")
    return lijst[:MAX_TEGELS] if MAX_TEGELS else lijst


# ------------------------------------------------------------------- AHN5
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


def ahn_bladen_downloaden(lijst):
    """Download de kaartbladen voor tegels die nog niet klaar zijn (inclusief rand). None = niets te doen."""
    te_doen = [(x, y) for x, y in lijst if not klaar(x, y)]
    if not te_doen:
        print("AHN5: alle tegels bestaan al, geen download nodig")
        return None
    gebied = union_all([box(x - RAND, y - RAND, x + TILE + RAND, y + TILE + RAND) for x, y in te_doen])
    bladen = kaartbladen_ahn5()
    nodig = bladen[bladen.intersection(gebied).area > 1].copy()
    print(f"{len(nodig)} kaartbladen nodig: {', '.join(sorted(nodig['AHN']))}")

    jaren = sorted({bestandsnaam(u)[:4] for k in KOLOM.values() for u in nodig[k]})
    print("Jaargang volgens bestandsnamen:", jaren)
    if len(jaren) != 1:
        print("LET OP: meerdere jaargangen, dus geen eenduidige vlucht voor dit gebied")

    for _, rij in nodig.iterrows():
        for soort, kol in KOLOM.items():
            download_blad(rij[kol], blad_pad(rij, soort))
    return nodig


def lees_ahn(soort, x, y, nodig, rand=RAND):
    """Venster uit de AHN5-kaartbladen: tegel (x, y) plus `rand` m eromheen, op 0,5 m. Ontbrekend = NODATA."""
    x0, y0, x1, y1 = x - rand, y - rand, x + TILE + rand, y + TILE + rand
    uit = np.full((round((y1 - y0) / OUT_RES), round((x1 - x0) / OUT_RES)), NODATA, dtype="float32")
    for _, r in nodig[nodig.intersection(box(x0, y0, x1, y1)).area > 1].iterrows():
        with rasterio.open(blad_pad(r, soort)) as s:
            assert abs(s.res[0] - OUT_RES) < 1e-9, f"{blad_pad(r, soort).name}: celgrootte {s.res[0]} m"
            b = s.bounds
            ax0, ax1, ay0, ay1 = max(x0, b.left), min(x1, b.right), max(y0, b.bottom), min(y1, b.top)
            if ax1 <= ax0 or ay1 <= ay0:
                continue
            w, h = round((ax1 - ax0) / OUT_RES), round((ay1 - ay0) / OUT_RES)
            data = s.read(1, window=Window(round((ax0 - b.left) / OUT_RES),
                                           round((b.top - ay1) / OUT_RES), w, h)).astype("float32")
            if s.nodata is not None:
                data[data == s.nodata] = NODATA
        kol, rij = round((ax0 - x0) / OUT_RES), round((y1 - ay1) / OUT_RES)
        blok = uit[rij:rij + h, kol:kol + w]               # een venster (view) in de uitvoer
        leeg = blok == NODATA
        blok[leeg] = data[leeg]
    return uit


def geldig(a):
    """False voor NODATA, NaN en onrealistische waarden."""
    return (a > -50) & (a < 500)


def maak_hoogte(x, y, nodig):
    """
    Vult de gaten in de DTM (gebouwen, water, bruggen, auto's) op door te interpoleren vanuit het maaiveld
    eromheen, en rekent de hoogte uit: DSM minus opgevulde DTM. Maakt ndsm_gevuld en dtm_gat.
    """
    dsm = lees_ahn("dsm", x, y, nodig)
    dtm = lees_ahn("dtm", x, y, nodig)
    ok_dsm, ok_dtm = geldig(dsm), geldig(dtm)
    gevuld = fillnodata(np.where(ok_dtm, dtm, NODATA).astype("float32"), mask=ok_dtm.astype("uint8"),
                        max_search_distance=ZOEKAFSTAND, smoothing_iterations=0)
    ndsm = np.where(ok_dsm & (gevuld != NODATA), np.clip(dsm - gevuld, 0, None), NODATA).astype("float32")

    k = ZOEKAFSTAND                                        # de rand (in cellen) weer afknippen
    kern = (slice(k, -k), slice(k, -k))
    transform = from_origin(x, y + TILE, OUT_RES, OUT_RES)
    gat = (~ok_dtm)[kern].astype("uint8")
    schrijf(pad("ndsm_gevuld", x, y), ndsm[kern], transform, NODATA)
    schrijf(pad("dtm_gat", x, y), gat, transform, 255)
    print(f"  DTM-gaten {gat.mean():.1%} | nDSM zonder waarde {(ndsm[kern] == NODATA).mean():.1%}")


# ------------------------------------------------------------ lagen combineren
def lees_tegel(x, y, lagen=("ndsm_gevuld", "dtm_gat")):
    """
    Laad lagen van één tegel als gemaskeerde arrays op exact dezelfde grid.
    Gebruik: lagen, transform = lees_tegel(x, y); lagen["ndsm_gevuld"], lagen["dtm_gat"]
    De ruwe nDSM (alleen waar de DTM bestond) is ndsm_gevuld waar dtm_gat == 0.
    """
    uit, ref = {}, None
    for laag in lagen:
        with rasterio.open(pad(laag, x, y)) as src:
            uit[laag] = src.read(1, masked=True)
            if ref is None:
                ref = (src.transform, src.shape)
            elif src.shape != ref[1] or any(abs(a - b) > 1e-6 for a, b in zip(src.transform, ref[0])):
                raise ValueError(f"Laag '{laag}' ligt niet op dezelfde grid als '{lagen[0]}' (tegel {x},{y})")
    return uit, ref[0]


# ----------------------------------------------------------------- verwerken
def verwerk_tegel(x, y, nodig):
    if not klaar(x, y):
        maak_hoogte(x, y, nodig)
    # Volgende stappen komen hier: NDVI, verschuiving, klassen


if __name__ == "__main__":
    lijst = kies_tegels()
    nodig = ahn_bladen_downloaden(lijst)
    for i, (x, y) in enumerate(lijst, 1):
        print(f"[{i}/{len(lijst)}] tegel {x},{y}", flush=True)
        verwerk_tegel(x, y, nodig)
    print("Klaar:", AHN5_MAP)