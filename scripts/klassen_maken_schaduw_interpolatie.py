"""
klassen_maken.py  -  maakt voor elke tegel een klassenraster en telt de oppervlakte per klasse.

Klassen (band 1, uint8):  0 niet_groen | 1 gras | 2 laag_groen | 3 boom | 255 geen gegevens
Band 2 (uint8): 1 = deze cel is ingevuld uit de omgeving (schaduwzone van een boom), anders 0

Regel: groen = NDVI > 0,0; kroon = hoge (>= 2,5 m) groene cellen, kleine gaten (<= 30 m2) in een kroon gevuld;
de rest van het groen is gras (< 0,5 m) of laag groen (>= 0,5 m).
Daarna (SCHADUW_REGEL): gras/laag groen in de 'schaduwzone' van een hoge cel (de luchtfoto kijkt schuin) is onbetrouwbaar
en wordt opnieuw bepaald uit de omringende betrouwbare cellen (INVULLEN).
Leest:     data/bomen/ndvi_gecorrigeerd_v2 en de nDSM-tegels.
Schrijft:  data/bomen/{NAAM}/{x}_{y}_{NAAM}.tif en data/bomen/{NAAM}_oppervlak.csv
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bomen_amsterdam as b                 # eerst importeren: zet de DLL-paden goed
import klassen_test as k                    # hier staat de classificatiefunctie

import time

import numpy as np
import pandas as pd
import rasterio
from rasterio.features import geometry_mask
from scipy import ndimage as ndi

# --- instellingen -----------------------------------------------------------------------------
PARAMS = dict(dilat_m=0, vul_m2=30, hmin_obj=2.5, min_obj_m2=0)   # uit klassen_test.py

# Schaduwzone: de luchtfoto kijkt schuin, dus het beeld van een kroon valt over het maaiveld naast de boom
# (aan de zuid-/zuidoostkant). Een cel is 'besmet' als er in de richting van de verschuiving een hogere cel
# (>= HMIN_BOOM) ligt op een afstand <= verschuiving(hoogteverschil) + MARGE_M, en dicht bij die lijn (PERP_M).
SCHADUW_REGEL = True
B_NOORD = 0.20             # m verschuiving naar het noorden per m hoogte (park: ~0,17)
B_WEST = 0.08              # m verschuiving naar het westen per m hoogte; 0 = puur zuid; hoger = meer zuidoost
MARGE_M = 1.5              # extra marge in de lengte (restverschuiving)
PERP_M = 1.0               # marge dwars op de richting
HMIN_BOOM = 2.5
HMIN_SPRONG = 2.0          # de hoge cel moet minstens zoveel m hoger zijn dan de cel zelf

# Invullen: besmette gras/laag-groen-cellen krijgen groen/niet-groen van de betrouwbare omgeving.
INVULLEN = True
VUL_STRAAL_M = 3.0         # meerderheid binnen deze straal
VUL_MAX_M = 8.0            # geen betrouwbare cel binnen deze afstand -> niet_groen
# ----------------------------------------------------------------------------------------------

NDVI_MAP = b.DATA / "bomen" / "ndvi_gecorrigeerd_v2"
NAAM = "klassen_schaduw_interpolatie"          # <-- map- en bestandsnaam (hier aanpassen)
UIT = b.DATA / "bomen" / NAAM
CSV = b.DATA / "bomen" / f"{NAAM}_oppervlak.csv"
GEEN = 255
NAMEN = ["niet_groen", "gras", "laag_groen", "boom"]
UIT.mkdir(parents=True, exist_ok=True)


def schaduwzone(h, res=b.OUT_RES):
    """Boolean raster: cellen waar het beeld van een hogere cel ten noordwesten het maaiveld/lage groen kan bedekken."""
    hh = np.clip(h, 0, 40)
    lengte = float(np.hypot(B_NOORD, B_WEST))
    un, uw = B_NOORD / lengte, B_WEST / lengte                 # eenheidsvector (noord, west)
    maxn = int(np.ceil((lengte * 40 + MARGE_M) / res))
    zone = np.zeros(h.shape, bool)
    nr, nc = h.shape
    for kk in range(0, maxn + 1):                              # kk cellen naar het noorden
        for jj in range(-maxn, maxn + 1):                      # jj cellen naar het westen
            if kk == 0 and jj <= 0:
                continue
            sn, sw = kk * res, jj * res
            langs = sn * un + sw * uw
            dwars = abs(sn * uw - sw * un)
            if langs <= 0 or dwars > PERP_M or langs > lengte * 40 + MARGE_M:
                continue
            c0, c1 = max(jj, 0), nc + min(jj, 0)
            if c1 <= c0 or kk >= nr:
                continue
            hn = np.zeros_like(hh)                             # hoogte van de cel kk rijen noordelijk, jj kolommen westelijk
            hn[kk:nr, c0:c1] = hh[0:nr - kk, c0 - jj:c1 - jj]
            sprong = hn - hh
            zone |= (hn >= HMIN_BOOM) & (sprong >= HMIN_SPRONG) & (langs <= lengte * sprong + MARGE_M)
    return zone


def vul_in(klas, h, zone, geldig, res=b.OUT_RES):
    """Besmette gras/laag-groen-cellen: groen of niet uit de betrouwbare omgeving; type (gras/laag groen) uit eigen hoogte."""
    doel = zone & ((klas == 1) | (klas == 2))
    if not doel.any():
        return klas, doel
    stem = geldig & ~zone & (h < HMIN_BOOM) & (klas <= 2)       # betrouwbare grond/laag groen (geen kroon, geen gebouw)
    groen = stem & ((klas == 1) | (klas == 2))
    size = int(2 * round(VUL_STRAAL_M / res) + 1)
    n = ndi.uniform_filter(stem.astype("float32"), size=size, mode="constant")
    g = ndi.uniform_filter(groen.astype("float32"), size=size, mode="constant")
    heeft = n > 0.5 / (size * size)                             # minstens 1 stemmende cel in het venster
    groen_voor = np.where(heeft, g / np.maximum(n, 1e-9) > 0.5, False)
    # geen stemmer in het venster: dichtstbijzijnde stemmer binnen VUL_MAX_M
    ver = doel & ~heeft
    if ver.any() and stem.any():
        d, (ri, ci) = ndi.distance_transform_edt(~stem, return_indices=True)
        nabij = groen[ri, ci] & (d * res <= VUL_MAX_M)
        groen_voor = np.where(ver, nabij, groen_voor)
    nieuw = klas.copy()
    nieuw[doel & ~groen_voor] = 0
    nieuw[doel & groen_voor & (h < 0.5)] = 1
    nieuw[doel & groen_voor & (h >= 0.5)] = 2
    return nieuw, doel


def maak_tegel(x, y, grens):
    doel = UIT / f"{x}_{y}_{NAAM}.tif"
    lagen, transform = b.lees_tegel(x, y)
    nsdm = lagen["ndsm_gevuld"]
    with rasterio.open(NDVI_MAP / f"{x}_{y}_ndvi.tif") as s:
        ndvi = s.read(1)
    ndvi = np.where(ndvi == b.NODATA, np.nan, ndvi).astype("float32")
    h = nsdm.astype("float32").filled(0)
    klas = k.classificeer(h, ndvi, **PARAMS)
    geldig = ~(np.isnan(ndvi) | np.ma.getmaskarray(nsdm))
    gevuld = np.zeros(klas.shape, bool)
    if SCHADUW_REGEL:
        zone = schaduwzone(h)
        if INVULLEN:
            klas, gevuld = vul_in(klas, h, zone, geldig)
        else:
            gevuld = zone & ((klas == 1) | (klas == 2))
            klas = klas.copy()
            klas[gevuld] = 0
    klas[~geldig] = GEEN
    gevuld &= geldig
    with rasterio.open(doel, "w", driver="GTiff", height=klas.shape[0], width=klas.shape[1], count=2, dtype="uint8",
                       crs="EPSG:28992", transform=transform, nodata=GEEN, compress="deflate") as dst:
        dst.write(klas, 1)
        dst.write(gevuld.astype("uint8"), 2)
        dst.set_band_description(1, "klasse")
        dst.set_band_description(2, "ingevuld")
    binnen = ~geometry_mask([grens], out_shape=klas.shape, transform=transform)      # alleen binnen de gemeentegrens
    cel_ha = b.OUT_RES ** 2 / 10000
    rij = dict(x=x, y=y)
    for i, naam in enumerate(NAMEN):
        rij[naam + "_ha"] = round(float(((klas == i) & binnen).sum()) * cel_ha, 3)
    rij["geen_gegevens_ha"] = round(float(((klas == GEEN) & binnen).sum()) * cel_ha, 3)
    rij["waarvan_ingevuld_ha"] = round(float((gevuld & binnen).sum()) * cel_ha, 3)
    return rij


if __name__ == "__main__":
    grens = b.gemeentegrens()
    tegels = sorted((int(p.name.split("_")[0]), int(p.name.split("_")[1])) for p in NDVI_MAP.glob("*_ndvi.tif"))
    rijen = []
    for i, (x, y) in enumerate(tegels, 1):
        t = time.perf_counter()
        rijen.append(maak_tegel(x, y, grens))
        print(f"[{i}/{len(tegels)}] {x},{y} | {time.perf_counter() - t:.0f} s", flush=True)
    df = pd.DataFrame(rijen)
    df.to_csv(CSV, index=False)
    tot = df[[n + "_ha" for n in NAMEN] + ["geen_gegevens_ha", "waarvan_ingevuld_ha"]].sum()
    gedekt = tot[[n + "_ha" for n in NAMEN]].sum()
    print("\nOppervlakte binnen de gemeentegrens (inclusief water):")
    for n in NAMEN:
        print(f"  {n:11s} {tot[n + '_ha']:9.0f} ha   {100 * tot[n + '_ha'] / gedekt:5.1f}%")
    print(f"  {'geen gegevens':11s} {tot['geen_gegevens_ha']:9.0f} ha")
    print(f"  waarvan ingevuld (in bovenstaande klassen): {tot['waarvan_ingevuld_ha']:.0f} ha")
    print("Klaar ->", UIT, "en", CSV)