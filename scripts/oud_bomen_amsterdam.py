"""
bomen_amsterdam.py

Per tegel van 1 x 1 km, op hetzelfde 0,5 m-raster:
  - AHN5: DSM en DTM uit de kaartbladen knippen en de nDSM berekenen
  - CIR 2023 (25 cm, lokale TIF's): NDVI berekenen
Nieuwe lagen of analyses toevoegen: zie verwerk_tegel() en lees_tegel().
"""
import math
import os
import sys
import warnings
from pathlib import Path

# DLL-mappen van de conda-omgeving op het zoekpad, ook als de omgeving niet is geactiveerd
# (voorkomt crashes in de VS Code-kernel bij BLAS-bewerkingen zoals matrixvermenigvuldiging)
_env = Path(sys.prefix)
for _map in (_env / "Library" / "bin", _env / "Library" / "mingw-w64" / "bin",
             _env / "Library" / "usr" / "bin", _env / "Scripts"):
    if _map.exists():
        os.environ["PATH"] = str(_map) + os.pathsep + os.environ["PATH"]
        os.add_dll_directory(str(_map))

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
from rasterio.transform import from_origin
from rasterio.windows import Window
from rasterio.fill import fillnodata
from shapely import union_all
from shapely.geometry import box

# ---------------------------------------------------------------- instellingen
TILE = 1000        # m, tegelgrootte
OUT_RES = 0.5      # m, raster van alle lagen (gelijk aan AHN 0,5 m)
CIR_RES = 0.25     # m, celgrootte van de CIR-luchtfoto
NODATA = -9999

HMIN, HMAX = 2.5, 38.0     # boomhoogte-grenzen (m), voor controle en vervolgstappen
NDVI_DREMPEL = 0.0     # startwaarde uit de verdeling van de testtegel; zie de vergelijking per drempel
NDVI_DREMPEL_LAAG = NDVI_DREMPEL     # drempel voor gras en laag groen
NDVI_DREMPEL_HOOG = NDVI_DREMPEL     # drempel voor bomen (later eventueel anders)
STRUIK_MIN = 0.5                     # m: lager dan dit is gras, hoger is laag groen
ZOEKAFSTAND = 100                    # cellen (= 50 m) waarover DTM-gaten worden opgevuld

# (oost, noord) in m: hoeveel de NDVI moet opschuiven om op de AHN te passen (uitkomst van verschuiving.py)
CIR_VERSCHUIVING = {
    (120000, 487000): (-0.97, 0.63),
    (118000, 485000): (-0.63, 3.37),
}

TEST_TEGELS = [(120000, 487000), (118000, 485000)]   # vul de coördinaten van je parktegel in
MAX_TEGELS = None               # bijv. 3 voor een kleine test (alleen als TEST_TEGEL None is)

WFS_GEMEENTE = "https://service.pdok.nl/kadaster/bestuurlijkegebieden/wfs/v1_0"
# Kaartbladindex AHN5 (Ellipsis Drive). Het laag-ID kan veranderen als de index wordt vervangen.
AHN5_WFS = "https://api.ellipsis-drive.com/v3/ogc/wfs/65945b69-81df-4270-97f0-f029033154c1"
AHN5_LAAG = "layerId_01170035-93d3-4a38-b04c-8e7be7a7ca78"
KOLOM = {"dsm": "Oppervlaktemodel (DSM) ½m", "dtm": "Maaiveldmodel (DTM) ½m"}

# --------------------------------------------------------------------- mappen
WERK = Path(__file__).resolve().parents[3]          # werk
DATA = WERK / "gis" / "data"
AHN5_MAP = DATA / "ahn5"
CIR_MAP = DATA / "cir-2023-ortho"
BOMEN_MAP = DATA / "bomen"
BLADEN = AHN5_MAP / "kaartbladen"

# Eén plek waar elke laag zijn map heeft. Een nieuwe laag? Voeg hier een regel toe.
LAGEN = {
    "dsm": AHN5_MAP / "dsm",
    "dtm": AHN5_MAP / "dtm",
    "ndsm": AHN5_MAP / "ndsm",
    "dtm_gat": AHN5_MAP / "dtm_gat",
    "dtm_gevuld": AHN5_MAP / "dtm_gevuld",
    "ndsm_gevuld": AHN5_MAP / "ndsm_gevuld",
    "ndvi": BOMEN_MAP / "ndvi",
    "klassen": BOMEN_MAP / "klassen",
}
for _m in [BLADEN, *LAGEN.values()]:
    _m.mkdir(parents=True, exist_ok=True)


def pad(laag, x, y):
    """Eén plek voor de bestandsnaam van een tegel: {x}_{y}_{laag}.tif"""
    return LAGEN[laag] / f"{x}_{y}_{laag}.tif"


# ------------------------------------------------------------- tegelindeling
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


def kies_tegels():
    if TEST_TEGELS:
        print("Testmodus: tegels", TEST_TEGELS)
        return TEST_TEGELS
    lijst = list(tegels(gemeentegrens()))
    print(f"{len(lijst)} tegels in totaal")
    if MAX_TEGELS:
        lijst = lijst[:MAX_TEGELS]
        print(f"Testmodus: eerste {len(lijst)} tegels")
    return lijst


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
    """Download de kaartbladen voor tegels zonder nDSM. Geeft None als er niets te doen is."""
    te_doen = [(x, y) for x, y in lijst if not pad("ndsm", x, y).exists()]
    if not te_doen:
        print("AHN5: alle nDSM-tegels bestaan al, geen download nodig")
        return None
    bladen = kaartbladen_ahn5()
    gebied = union_all([box(x, y, x + TILE, y + TILE) for x, y in te_doen])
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


def knip_tegel(soort, x, y, nodig):
    """Knip een 1 km-tegel uit de lokale kaartbladen (ook over bladgrenzen heen), zonder merge."""
    doel = pad(soort, x, y)
    if doel.exists():
        return
    bbox = box(x, y, x + TILE, y + TILE)
    rijen = nodig[nodig.intersection(bbox).area > 1]
    if rijen.empty:
        raise FileNotFoundError(f"Geen kaartblad voor tegel {x},{y}")

    uit = np.full((CEL, CEL), NODATA, dtype="float32")
    crs = "EPSG:28992"
    for _, r in rijen.iterrows():
        with rasterio.open(blad_pad(r, soort)) as s:
            res = s.res[0]
            if abs(res - OUT_RES) > 1e-9:
                raise ValueError(f"{blad_pad(r, soort).name}: celgrootte {res} m, verwacht {OUT_RES} m")
            b = s.bounds
            x0, x1 = max(x, b.left), min(x + TILE, b.right)
            y0, y1 = max(y, b.bottom), min(y + TILE, b.top)
            if x1 <= x0 or y1 <= y0:
                continue
            kol, rij = int(round((x0 - b.left) / res)), int(round((b.top - y1) / res))
            w, h = int(round((x1 - x0) / res)), int(round((y1 - y0) / res))
            data = s.read(1, window=Window(kol, rij, w, h)).astype("float32")
            if s.nodata is not None:
                data[data == s.nodata] = NODATA
        okol, orij = int(round((x0 - x) / OUT_RES)), int(round((y + TILE - y1) / OUT_RES))
        blok = uit[orij:orij + h, okol:okol + w]          # een venster (view) in de uitvoer
        leeg = blok == NODATA
        blok[leeg] = data[leeg]

    with rasterio.open(doel, "w", driver="GTiff", height=CEL, width=CEL, count=1, dtype="float32",
                       crs=crs, transform=from_origin(x, y + TILE, OUT_RES, OUT_RES),
                       nodata=NODATA, compress="deflate") as dst:
        dst.write(uit, 1)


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

def maak_dtm_gevuld(x, y):
    """
    Vult de gaten in de DTM (gebouwen, water, bruggen, auto's) op door te interpoleren vanuit
    het maaiveld eromheen. Maakt dtm_gevuld (maaiveld zonder gaten) en dtm_gat (1 = DTM ontbrak).
    """
    doel, doel_gat = pad("dtm_gevuld", x, y), pad("dtm_gat", x, y)
    if doel.exists() and doel_gat.exists():
        return
    dtm, profile = lees(pad("dtm", x, y))
    gat = np.ma.getmaskarray(dtm)
    beeld = dtm.filled(NODATA).astype("float32")
    gevuld = fillnodata(beeld, mask=(~gat).astype("uint8"),
                        max_search_distance=ZOEKAFSTAND, smoothing_iterations=0)
    onbekend = gevuld == NODATA            # te ver van bekend maaiveld om op te vullen
    print(f"  DTM-gaten: {gat.mean():.1%} van de tegel | niet op te vullen: {onbekend.mean():.1%}")

    p = profile.copy()
    p.update(dtype="float32", nodata=NODATA, compress="deflate")
    with rasterio.open(doel, "w", **p) as dst:
        dst.write(gevuld, 1)
    with rasterio.open(doel_gat, "w", driver="GTiff", height=gat.shape[0], width=gat.shape[1],
                       count=1, dtype="uint8", crs=profile["crs"], transform=profile["transform"],
                       nodata=255, compress="deflate") as dst:
        dst.write(gat.astype("uint8"), 1)


def maak_ndsm_gevuld(x, y):
    """nDSM met opgevulde DTM: hoogte boven het (geschatte) maaiveld, ook boven gebouwen en water."""
    doel = pad("ndsm_gevuld", x, y)
    if doel.exists():
        return
    dsm, profile = lees(pad("dsm", x, y))
    with rasterio.open(pad("dtm_gevuld", x, y)) as src:
        gevuld = src.read(1)
    onbekend = gevuld == NODATA
    ndsm = np.ma.array(dsm.filled(0) - gevuld, mask=np.ma.getmaskarray(dsm) | onbekend)
    ndsm = ndsm.clip(0, None).astype("float32").filled(NODATA)
    profile.update(dtype="float32", nodata=NODATA, compress="deflate")
    with rasterio.open(doel, "w", **profile) as dst:
        dst.write(ndsm, 1)
# -------------------------------------------------------------------- CIR / NDVI
CIR_PX = int(round(TILE / CIR_RES))      # 4000 cellen per tegel in de CIR-foto
CEL = int(round(TILE / OUT_RES))         # 2000 cellen per tegel in alle lagen
F = int(round(OUT_RES / CIR_RES))        # 2: aggregatiefactor 25 cm -> 0,5 m


def bouw_cir_index():
    index = []
    for p in sorted(CIR_MAP.rglob("*.tif")):
        with rasterio.open(p) as s:
            index.append((p, s.bounds))
    if not index:
        raise FileNotFoundError(f"Geen TIF-bestanden gevonden in {CIR_MAP}")
    print(f"{len(index)} CIR-bestanden geïndexeerd")
    with rasterio.open(index[0][0]) as s:
        print("  Opslag (eerste bestand):", s.tags(ns="IMAGE_STRUCTURE"))
    return index


def zoek_cir_bestand(index, x, y):
    for p, b in index:
        if b.left <= x and x + TILE <= b.right and b.bottom <= y and y + TILE <= b.top:
            return p, b
    raise FileNotFoundError(f"Geen CIR-bestand dat tegel {x},{y} volledig dekt")


def bereken_ndvi(index, x, y, dx=0.0, dy=0.0):
    """NDVI van tegel (x, y) op 0,5 m. De NDVI schuift dx m naar het oosten en dy m naar het noorden."""
    p, b = zoek_cir_bestand(index, x, y)
    col = int(round((x - dx - b.left) / CIR_RES))
    rij = int(round((b.top - (y + TILE - dy)) / CIR_RES))
    with rasterio.open(p) as s:
        if s.count < 2:
            raise ValueError(f"{p.name} heeft maar {s.count} band(en)")
        data = s.read([1, 2], window=Window(col, rij, CIR_PX, CIR_PX),
                      boundless=True, fill_value=0).astype("float32")
    nir, rood = data[0], data[1]                       # CIR (IRG): band 1 = NIR, band 2 = rood
    som = nir + rood
    ndvi = np.where(som > 0, (nir - rood) / np.where(som > 0, som, 1), np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ndvi05 = np.nanmean(ndvi.reshape(CEL, F, CEL, F), axis=(1, 3))   # 0,25 m -> 0,5 m
    return np.nan_to_num(ndvi05, nan=NODATA).astype("float32")


def maak_ndvi(index, x, y):
    doel = pad("ndvi", x, y)
    if doel.exists():
        return
    dx, dy = CIR_VERSCHUIVING.get((x, y), (0.0, 0.0))
    ndvi05 = bereken_ndvi(index, x, y, dx, dy)
    with rasterio.open(doel, "w", driver="GTiff", height=CEL, width=CEL, count=1, dtype="float32",
                       crs="EPSG:28992", transform=from_origin(x, y + TILE, OUT_RES, OUT_RES),
                       nodata=NODATA, compress="deflate") as dst:
        dst.write(ndvi05, 1)


# ------------------------------------------------------------ lagen combineren
def lees_tegel(x, y, lagen=("ndsm", "ndvi")):
    """
    Laad lagen van één tegel als gemaskeerde arrays op exact dezelfde grid.
    Gebruik: lagen, transform = lees_tegel(x, y); lagen["ndsm"], lagen["ndvi"]
    Nieuwe laag later? Voeg hem toe aan LAGEN en roep lees_tegel(x, y, ("ndsm", "ndvi", "nieuw")) aan.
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


def _gem(a):
    m = a.mean()
    return float("nan") if m is np.ma.masked else float(m)


def controle_ndvi(x, y):
    """Is de NDVI hoger op cellen > 2,5 m dan op het maaiveld? Zo niet, dan klopt er iets niet."""
    lagen, _ = lees_tegel(x, y, ("ndsm", "ndvi"))
    ndsm, ndvi = lagen["ndsm"], lagen["ndvi"]
    hoog = ((ndsm >= HMIN) & (ndsm <= HMAX)).filled(False)
    laag = (ndsm < 0.5).filled(False)
    print(f"  Gem. NDVI op cellen {HMIN}-{HMAX:.0f} m: {_gem(ndvi[hoog]):.3f} | op maaiveld: {_gem(ndvi[laag]):.3f}")

KLASSEN = {
    1: "boom (groen, hoger dan 2,5 m)",
    2: "laag groen (0,5-2,5 m)",
    3: "gras (groen, lager dan 0,5 m)",
    4: "groen boven gebouw of water (hoogte onzeker)",
    5: "hoog, niet groen",
    6: f"hoger dan {HMAX:.0f} m",
    0: "overig (laag, niet groen)",
}


def maak_klassen(x, y, drempel_laag=None, drempel_hoog=None, doel=None):
    drempel_laag = NDVI_DREMPEL_LAAG if drempel_laag is None else drempel_laag
    drempel_hoog = NDVI_DREMPEL_HOOG if drempel_hoog is None else drempel_hoog
    doel = Path(doel) if doel else pad("klassen", x, y)
    if doel.exists():
        return
    lagen, transform = lees_tegel(x, y, ("ndsm_gevuld", "ndvi", "dtm_gat"))
    h, ndvi = lagen["ndsm_gevuld"], lagen["ndvi"]
    gat = lagen["dtm_gat"].filled(0) == 1                     # plekken waar de DTM ontbrak

    leeg = np.ma.getmaskarray(h) | np.ma.getmaskarray(ndvi)
    hh = h.filled(0)
    groen_laag = (ndvi > drempel_laag).filled(False)
    groen_hoog = (ndvi > drempel_hoog).filled(False)
    te_hoog = hh > HMAX
    hoog = (hh >= HMIN) & ~te_hoog

    klasse = np.zeros(hh.shape, dtype="uint8")
    klasse[groen_laag & (hh < STRUIK_MIN)] = 3
    klasse[groen_laag & (hh >= STRUIK_MIN) & (hh < HMIN)] = 2
    klasse[groen_hoog & hoog & ~gat] = 1
    klasse[groen_hoog & hoog & gat] = 4
    klasse[hoog & ~groen_hoog] = 5
    klasse[te_hoog] = 6
    klasse[leeg] = 255

    with rasterio.open(doel, "w", driver="GTiff", height=klasse.shape[0], width=klasse.shape[1],
                       count=1, dtype="uint8", crs="EPSG:28992", transform=transform,
                       nodata=255, compress="deflate") as dst:
        dst.write(klasse, 1)
    print(f"  klassen (drempel laag {drempel_laag}, hoog {drempel_hoog}): " +
          " | ".join(f"{k} {(klasse == k).mean():.1%}" for k in KLASSEN))

# ----------------------------------------------------------------- verwerken
def verwerk_tegel(x, y, nodig, cir_index):
    print(f"Tegel {x},{y}", flush=True)

    # 1. AHN5: DSM en DTM knippen, nDSM berekenen
    if not pad("ndsm", x, y).exists():
        print("  DSM knippen ...", flush=True)
        knip_tegel("dsm", x, y, nodig)
        print("  DTM knippen ...", flush=True)
        knip_tegel("dtm", x, y, nodig)
        print("  nDSM berekenen ...", flush=True)
        maak_ndsm(x, y)
    else:
        print("  nDSM bestaat al")

    # 2. CIR: NDVI berekenen
    print("  NDVI berekenen ...", flush=True)
    maak_ndvi(cir_index, x, y)
    controle_ndvi(x, y)

    # 3. AHN5: DTM-gaten opvullen en de nDSM opnieuw berekenen
    print("  DTM opvullen en nDSM herberekenen ...", flush=True)
    maak_dtm_gevuld(x, y)
    maak_ndsm_gevuld(x, y)

    # 4. Indelen in klassen (nDSM gevuld + NDVI)
    maak_klassen(x, y)

    # 5. Vervolgstappen komen hier (bijvoorbeeld BAG-panden)
    print("  klaar", flush=True)


if __name__ == "__main__":
    lijst = kies_tegels()
    nodig = ahn_bladen_downloaden(lijst)
    cir_index = bouw_cir_index()
    for x, y in lijst:
        verwerk_tegel(x, y, nodig, cir_index)
    print("Klaar. AHN5-lagen:", AHN5_MAP, "| NDVI:", LAGEN["ndvi"])
