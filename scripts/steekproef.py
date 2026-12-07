"""
steekproef.py  -  maakt de punten die je met de hand labelt op de luchtfoto.

Opzet: 3 kwaliteitsvlaggen (goed, matig, onzeker) x 3 hoogteklassen (laag < 0,5 m, midden 0,5-2,5 m,
hoog >= 2,5 m) = 9 groepen met elk PER_STRATUM punten, verdeeld over willekeurige blokken.

Schrijft in data/bomen/steekproef:
  steekproef.gpkg        de punten (alleen id, echt, opmerking) -> dit open je in QGIS en vul je in
  steekproef_info.csv    alles wat de computer weet (vlag, hoogte, NDVI, helft) -> blijft verborgen tot de analyse
Het script weigert te draaien als steekproef.gpkg al bestaat, zodat je labels nooit worden overschreven.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bomen_amsterdam as b                 # eerst importeren: zet de DLL-paden goed

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from shapely.geometry import Point

# --- instellingen -----------------------------------------------------------------------------
SEED = 42
N_BLOKKEN = 60          # willekeurige blokken per kwaliteitsvlag
PER_STRATUM = 40        # punten per combinatie van vlag en hoogteklasse (9 x 40 = 360 punten)
MIN_AFSTAND = 10        # m, minimale afstand tussen twee punten
# ----------------------------------------------------------------------------------------------

BLOK = 500
BL = int(BLOK / b.OUT_RES)                       # cellen per blokzijde
KWALITEIT = b.DATA / "bomen" / "kwaliteit_blokken.csv"
NDVI_MAP = b.DATA / "bomen" / "ndvi_gecorrigeerd_v2"
UIT = b.DATA / "bomen" / "steekproef"
GPKG, INFO = UIT / "steekproef.gpkg", UIT / "steekproef_info.csv"
VLAGGEN = ["goed", "matig", "onzeker"]
KLASSEN = {"h_laag": (-1.0, 0.5), "h_midden": (0.5, 2.5), "h_hoog": (2.5, 1000.0)}


def trek_punten(blokken):
    """Per blok maximaal één punt per hoogteklasse. Een tegel wordt maar één keer ingelezen."""
    rng = np.random.default_rng(SEED)
    punten, gekozen = [], []
    for (tx, ty), groep in blokken.groupby(["tx", "ty"]):
        lagen, transform = b.lees_tegel(int(tx), int(ty))
        h = lagen["ndsm_gevuld"].astype("float32").filled(np.nan)
        gat = lagen["dtm_gat"].filled(1) == 1
        with rasterio.open(NDVI_MAP / f"{tx}_{ty}_ndvi.tif") as s:
            ndvi = s.read(1)
        ndvi = np.where(ndvi == b.NODATA, np.nan, ndvi)
        for _, rij in groep.iterrows():
            bx, by = int(rij.x - tx), int(rij.y - ty)
            r0, c0 = (b.TILE - by - BLOK) * 2, bx * 2
            sl = (slice(r0, r0 + BL), slice(c0, c0 + BL))
            hb, nb, gb = h[sl], ndvi[sl], gat[sl]
            for klasse, (lo, hi) in KLASSEN.items():
                kan = np.flatnonzero((hb >= lo) & (hb < hi) & np.isfinite(nb))
                rng.shuffle(kan)
                for i in kan[:50]:                                   # een paar pogingen i.v.m. de minimale afstand
                    r, c = divmod(int(i), BL)
                    x, y = transform * (c0 + c + 0.5, r0 + r + 0.5)
                    if gekozen and np.min(np.hypot(np.array(gekozen)[:, 0] - x, np.array(gekozen)[:, 1] - y)) < MIN_AFSTAND:
                        continue
                    gekozen.append((x, y))
                    punten.append(dict(x=round(float(x), 2), y=round(float(y), 2), tegel_x=int(tx), tegel_y=int(ty),
                                       blok_x=int(rij.x), blok_y=int(rij.y), vlag=rij.vlag, rest_m=rij.rest_m,
                                       bron=rij.bron, hoogteklasse=klasse, h_m=round(float(hb[r, c]), 2),
                                       boven_gat=bool(gb[r, c]), ndvi=round(float(nb[r, c]), 3)))
                    break
        print(f"  tegel {tx},{ty}: {len(punten)} kandidaten tot nu toe", flush=True)
    return pd.DataFrame(punten)


if __name__ == "__main__":
    if GPKG.exists():
        sys.exit(f"{GPKG} bestaat al. Niet overschreven, zodat je labels veilig blijven. "
                 "Hernoem of verwijder het bestand als je opnieuw wilt beginnen.")
    UIT.mkdir(parents=True, exist_ok=True)

    kw = pd.read_csv(KWALITEIT)
    kw = kw[kw.vlag.isin(VLAGGEN)].copy()
    kw["tx"], kw["ty"] = kw.x // 1000 * 1000, kw.y // 1000 * 1000
    kw = kw[[(NDVI_MAP / f"{tx}_{ty}_ndvi.tif").exists() for tx, ty in zip(kw.tx, kw.ty)]]
    blokken = pd.concat([kw[kw.vlag == v].sample(min(N_BLOKKEN, (kw.vlag == v).sum()), random_state=SEED)
                         for v in VLAGGEN])
    print(f"{len(blokken)} blokken gekozen; punten trekken ...")
    kand = trek_punten(blokken.sort_values(["tx", "ty"]))

    # per groep (vlag x hoogteklasse) PER_STRATUM punten overhouden, en de groep in twee helften splitsen
    rng = np.random.default_rng(SEED + 1)
    delen = []
    for (v, k), g in kand.groupby(["vlag", "hoogteklasse"]):
        g = g.sample(min(PER_STRATUM, len(g)), random_state=SEED).copy()
        g["deel"] = np.where(np.arange(len(g)) % 2 == 0, "afstemmen", "toetsen")
        if len(g) < PER_STRATUM:
            print(f"LET OP: groep {v} / {k} heeft maar {len(g)} punten (gewenst {PER_STRATUM})")
        delen.append(g)
    df = pd.concat(delen).sample(frac=1, random_state=SEED).reset_index(drop=True)   # door elkaar
    df.insert(0, "id", np.arange(1, len(df) + 1))

    gdf = gpd.GeoDataFrame({"id": df.id, "echt": "", "opmerking": ""},
                           geometry=[Point(x, y) for x, y in zip(df.x, df.y)], crs="EPSG:28992")
    gdf.to_file(GPKG, layer="steekproef", driver="GPKG")
    df.to_csv(INFO, index=False)
    print(f"\n{len(df)} punten geschreven:\n  {GPKG}\n  {INFO}\n")
    print(pd.crosstab(df.vlag, df.hoogteklasse).to_string())