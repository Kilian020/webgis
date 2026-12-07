"""
klassen_maken.py  -  maakt voor elke tegel een klassenraster en telt de oppervlakte per klasse.

Klassen (uint8):  0 niet_groen | 1 gras | 2 laag_groen | 3 boom | 255 geen gegevens
Regel: groen = NDVI > 0,0; kroon = hoge (>= 2,5 m) groene cellen, kleine gaten (<= 30 m2) in een kroon gevuld;
de rest van het groen is gras (< 0,5 m) of laag groen (>= 0,5 m).
Leest:     data/bomen/ndvi_gecorrigeerd_v2 en de nDSM-tegels.
Schrijft:  data/bomen/klassen/{x}_{y}_klassen.tif en data/bomen/klassen_oppervlak.csv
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

# --- instellingen -----------------------------------------------------------------------------
PARAMS = dict(dilat_m=0, vul_m2=30, hmin_obj=2.5, min_obj_m2=0)   # uit klassen_test.py
# Schaduwzone-regel: de luchtfoto kijkt schuin, dus het beeld van een kroon valt over het maaiveld naast de boom
# (hier: aan de zuid-/zuidoostkant). Een maaiveldcel is 'besmet' als er in de richting van de verschuiving een hoge cel
# (>= HMIN_BOOM) ligt op een afstand <= verschuiving(hoogte) + MARGE_M, en dicht bij die lijn (PERP_M).
# Zulke cellen worden niet_groen (we zien daar de kroon in plaats van de ondergrond).
SCHADUW_REGEL = False
B_NOORD = 0.20             # m verschuiving naar het noorden per m hoogte (park: ~0,17)
B_WEST = 0.08              # m verschuiving naar het westen per m hoogte; 0 = puur zuid; hoger = meer zuidoost
MARGE_M = 1.5              # extra marge in de lengte (restverschuiving)
PERP_M = 1.0               # marge dwars op de richting
HMIN_BOOM = 2.5
# ----------------------------------------------------------------------------------------------

NDVI_MAP = b.DATA / "bomen" / "ndvi_gecorrigeerd_v2"
UIT = b.DATA / "bomen" / "klassen_zonder_schaduwregel"
CSV = b.DATA / "bomen" / "klassen_oppervlak_zonder_schaduwregel.csv"
GEEN = 255
NAMEN = ["niet_groen", "gras", "laag_groen", "boom"]
UIT.mkdir(parents=True, exist_ok=True)


def schaduwzone(klas, h, res=b.OUT_RES):
    """Gras/laag groen op maaiveld (h < 0,5 m) in de 'schaduw' van een hoge cel ten noordwesten -> niet_groen."""
    hh = np.clip(h, 0, 40)
    lengte = float(np.hypot(B_NOORD, B_WEST))
    un, uw = B_NOORD / lengte, B_WEST / lengte                 # eenheidsvector (noord, west)
    maxn = int(np.ceil((lengte * 40 + MARGE_M) / res))
    besmet = np.zeros(klas.shape, bool)
    nr, nc = klas.shape
    for kk in range(0, maxn + 1):                              # kk cellen naar het noorden
        for jj in range(-maxn, maxn + 1):                      # jj cellen naar het westen
            if kk == 0 and jj <= 0:
                continue
            sn, sw = kk * res, jj * res
            langs = sn * un + sw * uw
            dwars = abs(sn * uw - sw * un)
            if langs <= 0 or dwars > PERP_M or langs > lengte * 40 + MARGE_M:
                continue
            hn = np.zeros_like(hh)                             # hoogte van de cel kk rijen noordelijk, jj kolommen westelijk
            r0, r1 = kk, nr
            c0, c1 = max(jj, 0), nc + min(jj, 0)
            if c1 <= c0:
                continue
            hn[r0:r1, c0:c1] = hh[0:nr - kk, c0 - jj:c1 - jj]
            besmet |= (hn >= HMIN_BOOM) & (langs <= lengte * hn + MARGE_M)
    doel = besmet & (h < 0.5) & ((klas == 1) | (klas == 2))
    klas = klas.copy()
    klas[doel] = 0
    return klas


def maak_tegel(x, y, grens):
    doel = UIT / f"{x}_{y}_klassen.tif"
    lagen, transform = b.lees_tegel(x, y)
    nsdm = lagen["ndsm_gevuld"]
    with rasterio.open(NDVI_MAP / f"{x}_{y}_ndvi.tif") as s:
        ndvi = s.read(1)
    ndvi = np.where(ndvi == b.NODATA, np.nan, ndvi).astype("float32")
    h = nsdm.astype("float32").filled(0)
    klas = k.classificeer(h, ndvi, **PARAMS)
    if SCHADUW_REGEL:
        klas = schaduwzone(klas, h)
    klas[np.isnan(ndvi) | np.ma.getmaskarray(nsdm)] = GEEN
    with rasterio.open(doel, "w", driver="GTiff", height=klas.shape[0], width=klas.shape[1], count=1, dtype="uint8",
                       crs="EPSG:28992", transform=transform, nodata=GEEN, compress="deflate") as dst:
        dst.write(klas, 1)
    binnen = ~geometry_mask([grens], out_shape=klas.shape, transform=transform)      # alleen binnen de gemeentegrens
    cel_ha = b.OUT_RES ** 2 / 10000
    rij = dict(x=x, y=y)
    for i, naam in enumerate(NAMEN):
        rij[naam + "_ha"] = round(float(((klas == i) & binnen).sum()) * cel_ha, 3)
    rij["geen_gegevens_ha"] = round(float(((klas == GEEN) & binnen).sum()) * cel_ha, 3)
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
    tot = df[[n + "_ha" for n in NAMEN] + ["geen_gegevens_ha"]].sum()
    gedekt = tot[[n + "_ha" for n in NAMEN]].sum()
    print("\nOppervlakte binnen de gemeentegrens (inclusief water):")
    for n in NAMEN:
        print(f"  {n:11s} {tot[n + '_ha']:9.0f} ha   {100 * tot[n + '_ha'] / gedekt:5.1f}%")
    print(f"  {'geen gegevens':11s} {tot['geen_gegevens_ha']:9.0f} ha")
    print("Klaar ->", UIT, "en", CSV)