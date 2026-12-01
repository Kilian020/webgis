"""
kwaliteit.py  -  geeft elk blok van 500 m een kwaliteitsvlag, op basis van wat er NA de correctie
nog aan verschuiving over is (gemeten op de gecorrigeerde NDVI van ronde 2).

Vlaggen:  goed (rest <= 1,0 m) | matig (<= 2,0 m) | onzeker (> 2,0 m) | geen_bomen (niet meetbaar)
Schrijft data/bomen/kwaliteit_blokken.csv. Zet in corrigeer_ndvi.py ROND = 2 voordat je dit draait.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verschuiving as v
import verschuiving_model as vm
import corrigeer_ndvi as c
import bomen_amsterdam as b

import time

import numpy as np
import pandas as pd
import rasterio

GOED, MATIG = 1.0, 2.0
UIT_CSV = b.DATA / "bomen" / "kwaliteit_blokken.csv"
MODEL_V2 = b.DATA / "bomen" / "verschuiving_model_v2.csv"

if c.ROND != 2:
    sys.exit("Zet ROND = 2 in corrigeer_ndvi.py: dit script meet op de gecorrigeerde NDVI van ronde 2.")


def vlag(rest, n_banden):
    if n_banden == 0:
        return "geen_bomen"
    return "goed" if rest <= GOED else "matig" if rest <= MATIG else "onzeker"


def meet_tegel(x, y):
    with rasterio.open(c.UIT / f"{x}_{y}_ndvi.tif") as s:
        ndvi = s.read(1)
    ndvi = np.where(ndvi == b.NODATA, np.nan, ndvi)
    lagen, _ = b.lees_tegel(x, y)
    ndsm = lagen["ndsm_gevuld"]
    gat = lagen["dtm_gat"].filled(1) == 1
    m_basis = ~np.ma.getmaskarray(ndsm) & ~gat
    h = np.clip(ndsm.filled(0), 0, 20)
    rijen = []
    for bx in range(0, b.TILE, vm.BLOK):
        for by in range(0, b.TILE, vm.BLOK):
            r0, c0 = (b.TILE - by - vm.BLOK) * 2, bx * 2
            sl = (slice(r0, r0 + vm.BL), slice(c0, c0 + vm.BL))
            res = [vm.meet_band(ndvi[sl], h[sl], m_basis[sl], lo, hi) for lo, hi in vm.BANDEN]
            res = [r for r in res if r]
            rest = max((np.hypot(r["oost"], r["noord"]) for r in res), default=np.nan)
            rijen.append(dict(x=x + bx, y=y + by, rest_m=round(float(rest), 2) if res else np.nan,
                              n_banden=len(res), vlag=vlag(rest, len(res))))
    return rijen


if __name__ == "__main__":
    lijst = v.tegels_op_schijf()
    alle = []
    for i, (x, y) in enumerate(lijst, 1):
        if not (c.UIT / f"{x}_{y}_ndvi.tif").exists():
            print(f"[{i}/{len(lijst)}] {x},{y}: geen gecorrigeerde NDVI, overgeslagen")
            continue
        t = time.perf_counter()
        alle += meet_tegel(x, y)
        print(f"[{i}/{len(lijst)}] {x},{y} | {time.perf_counter() - t:.0f} s", flush=True)
    df = pd.DataFrame(alle)
    bron = pd.read_csv(MODEL_V2)[["x", "y", "bron"]]
    df = df.merge(bron, on=["x", "y"], how="left")
    df.to_csv(UIT_CSV, index=False)
    print("\nVlaggen per blok:")
    print(df.vlag.value_counts().to_string())
    print("\nVlag per herkomst van de parameters:")
    print(pd.crosstab(df.bron.str.replace(r"\(\d\)", "", regex=True), df.vlag).to_string())
    print("Klaar ->", UIT_CSV)