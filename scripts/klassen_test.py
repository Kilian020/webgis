"""
klassen_test.py  -  test de classificatie per object op je gelabelde steekproef.

Idee: een boom is een aaneengesloten stuk hoge, groene cellen (een kroon), niet een los punt. We
  1. nemen cellen die hoog (>= 2,5 m) en groen (NDVI > T) zijn,
  2. vullen kleine gaten in zo'n kroon (vul_m2),
  3. houden alleen objecten die groot en hoog genoeg zijn (min_obj_m2, hmin_obj),
  4. breiden elke kroon uit met groene cellen binnen dilat_m (de rand van een kroon is lager),
  5. de rest: groen laag (< 0,5 m) = gras, groen 0,5 m of hoger = laag groen, niet groen = niet_groen.
Het script probeert combinaties van deze instellingen op de afstemhelft van je punten, laat zien wat de beste
combinaties op de toetshelft scoren, en vergelijkt met de oude regel per cel.

Leest: data/bomen/steekproef/steekproef.gpkg (ingevuld) en steekproef_info.csv.
Schrijft: data/bomen/steekproef/klassen_test_punten.csv
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bomen_amsterdam as b                 # eerst importeren: zet de DLL-paden goed

import itertools

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from scipy import ndimage as ndi

# --- instellingen -----------------------------------------------------------------------------
T = 0.0             # NDVI-drempel voor groen (gekozen op de afstemhelft)
W = 80              # halve venstergrootte in cellen (80 = 40 m) rond elk punt
GRID = dict(dilat_m=[0, 1, 2], vul_m2=[0, 10, 30], hmin_obj=[2.5, 4, 6], min_obj_m2=[0, 4])
BASIS = (0, 0, 2.5, 0)          # de oude regel per cel: geen rand, geen gaten vullen, geen filter
# ----------------------------------------------------------------------------------------------

RES = b.OUT_RES
STEEK = b.DATA / "bomen" / "steekproef"
GPKG, INFO, UIT = STEEK / "steekproef.gpkg", STEEK / "steekproef_info.csv", STEEK / "klassen_test_punten.csv"
NDVI_MAP = b.DATA / "bomen" / "ndvi_gecorrigeerd_v2"
NAMEN = ["niet_groen", "gras", "laag_groen", "boom"]


def classificeer(h, ndvi, dilat_m, vul_m2, hmin_obj, min_obj_m2, t=T):
    """Klassecodes 0 niet_groen, 1 gras, 2 laag_groen, 3 boom voor een venster."""
    groen = np.nan_to_num(ndvi, nan=-9.0) > t
    kern = (h >= 2.5) & groen
    if vul_m2 > 0:                                           # kleine gaten in kronen vullen
        bg, n = ndi.label(~kern)
        if n:
            opp = np.bincount(bg.ravel(), minlength=n + 1)
            rand = np.unique(np.concatenate([bg[0], bg[-1], bg[:, 0], bg[:, -1]]))
            klein = opp <= vul_m2 / RES ** 2
            klein[0] = False
            klein[rand] = False                              # gaten die het venster uitlopen niet vullen
            kern = kern | klein[bg]
    lab, n = ndi.label(kern)
    boom = np.zeros(h.shape, bool)
    if n:
        opp = np.bincount(lab.ravel(), minlength=n + 1)[1:] * RES * RES
        hmax = np.asarray(ndi.maximum(h, lab, index=np.arange(1, n + 1)))
        goed = (opp >= min_obj_m2) & (hmax >= hmin_obj)
        boom = np.concatenate([[False], goed])[lab]
    if dilat_m > 0 and boom.any():                           # rand van de kroon meenemen
        dist = ndi.distance_transform_edt(~boom)
        boom = boom | ((dist * RES <= dilat_m) & groen)
    klas = np.zeros(h.shape, np.uint8)
    klas[groen & (h < 0.5)] = 1
    klas[groen & (h >= 0.5)] = 2
    klas[boom] = 3
    return klas


def vensters(punten):
    """Per punt een venster van hoogte en NDVI. Elke tegel wordt één keer ingelezen."""
    uit = {}
    for (tx, ty), g in punten.groupby(["tegel_x", "tegel_y"]):
        lagen, tr = b.lees_tegel(int(tx), int(ty))
        h = np.pad(lagen["ndsm_gevuld"].astype("float32").filled(0), W, constant_values=0)
        with rasterio.open(NDVI_MAP / f"{tx}_{ty}_ndvi.tif") as s:
            nd = s.read(1)
        nd = np.pad(np.where(nd == b.NODATA, np.nan, nd).astype("float32"), W, constant_values=np.nan)
        for _, r in g.iterrows():
            col, row = ~tr * (r.x, r.y)
            c, rr = int(col), int(row)
            uit[r.id] = (h[rr:rr + 2 * W + 1, c:c + 2 * W + 1].copy(), nd[rr:rr + 2 * W + 1, c:c + 2 * W + 1].copy())
    return uit


def voorspel(ids, vens, combo):
    return np.array([NAMEN[classificeer(*vens[i], *combo)[W, W]] for i in ids])


def rapport(df, pred, titel):
    ok = pred == df.echt.to_numpy()
    print(f"\n{titel}: {ok.mean():.3f}  (n={len(df)})")
    print(pd.crosstab(df.echt.to_numpy(), pred, rownames=["echt"], colnames=["voorspeld"], margins=True).to_string())
    for k in ["boom", "laag_groen", "gras", "niet_groen"]:
        tp = ((df.echt.to_numpy() == k) & (pred == k)).sum()
        print(f"  {k:11s} herkenning {tp / max((df.echt == k).sum(), 1):.2f}   precisie {tp / max((pred == k).sum(), 1):.2f}")
    print("  per kwaliteitsvlag:", ", ".join(f"{v} {ok[(df.vlag == v).to_numpy()].mean():.2f}" for v in ["goed", "matig", "onzeker"]))


if __name__ == "__main__":
    g = gpd.read_file(GPKG)[["id", "echt"]]
    d = pd.read_csv(INFO).merge(g, on="id")
    d = d[d.echt.isin(NAMEN)].reset_index(drop=True)               # 'onzeker' en lege labels tellen niet mee
    print(f"{len(d)} gelabelde punten (zonder 'onzeker'); vensters inlezen ...", flush=True)
    vens = vensters(d)

    afs, toe = d[d.deel == "afstemmen"], d[d.deel == "toetsen"]
    rijen = []
    for combo in itertools.product(*GRID.values()):
        pa, pt = voorspel(afs.id, vens, combo), voorspel(toe.id, vens, combo)
        rijen.append(dict(zip(GRID, combo), afstemmen=(pa == afs.echt.to_numpy()).mean(),
                          toetsen=(pt == toe.echt.to_numpy()).mean()))
    res = pd.DataFrame(rijen).sort_values("afstemmen", ascending=False)
    basis = res[(res[list(GRID)].to_numpy() == np.array(BASIS)).all(axis=1)].iloc[0]
    print("\nBeste 10 combinaties (gekozen op afstemmen, getoetst op toetsen):")
    print(res.head(10).round(3).to_string(index=False))
    print(f"\nOude regel per cel:  afstemmen {basis.afstemmen:.3f}   toetsen {basis.toetsen:.3f}")

    beste = tuple(res.iloc[0][list(GRID)])
    print("\nGekozen combinatie:", dict(zip(GRID, beste)))
    rapport(toe, voorspel(toe.id, vens, beste), "Toetshelft, nieuwe regel")
    rapport(toe, voorspel(toe.id, vens, BASIS), "Toetshelft, oude regel")
    rapport(d, voorspel(d.id, vens, beste), "Alle punten, nieuwe regel (per vlag)")

    d["voorspeld_nieuw"], d["voorspeld_oud"] = voorspel(d.id, vens, beste), voorspel(d.id, vens, BASIS)
    d.to_csv(UIT, index=False)
    print("\nPunten met voorspelling ->", UIT)