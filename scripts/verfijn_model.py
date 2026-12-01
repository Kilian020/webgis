"""
verfijn_model.py  -  tweede ronde: meet wat er na de eerste correctie nog aan verschuiving over is
(per blok van 500 m, per hoogteband), en tel dat op bij a en b. Schrijft verschuiving_model_v2.csv.
Gebruikt de bestanden in data/bomen/ndvi_gecorrigeerd (ronde 1). Draai dit dus niet twee keer
op hetzelfde resultaat van ronde 2: ronde 2 meet altijd tegen ronde 1.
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

# --- instellingen -----------------------------------------------------------------------------
TEGELS = None
vm.MIN_WINST = 0.002          # na ronde 1 is de winst klein; de piek is dan nog wel bruikbaar
# ----------------------------------------------------------------------------------------------

RESIDU = b.DATA / "bomen" / "verschuiving_model_residu.csv"
MODEL_V2 = b.DATA / "bomen" / "verschuiving_model_v2.csv"
PAR = ["a_oost", "b_oost", "a_noord", "b_noord"]


def meet_residu(x, y):
    with rasterio.open(c.UIT / f"{x}_{y}_ndvi.tif") as s:
        ndvi = s.read(1)
    ndvi = np.where(ndvi == b.NODATA, np.nan, ndvi)
    lagen, _ = b.lees_tegel(x, y)
    ndsm = lagen["ndsm_gevuld"]
    gat = lagen["dtm_gat"].filled(1) == 1
    m_basis_t = ~np.ma.getmaskarray(ndsm) & ~gat
    h_t = np.clip(ndsm.filled(0), 0, 20)
    rijen = []
    for bx in range(0, b.TILE, vm.BLOK):
        for by in range(0, b.TILE, vm.BLOK):
            r0, c0 = (b.TILE - by - vm.BLOK) * 2, bx * 2
            sl = (slice(r0, r0 + vm.BL), slice(c0, c0 + vm.BL))
            res = [vm.meet_band(ndvi[sl], h_t[sl], m_basis_t[sl], lo, hi) for lo, hi in vm.BANDEN]
            ok, a_o, b_o, a_n, b_n = vm.pas_lijn(res)
            rijen.append(dict(x=x + bx, y=y + by, ok_res=ok, ra_oost=a_o, rb_oost=b_o, ra_noord=a_n, rb_noord=b_n))
    return rijen


if __name__ == "__main__":
    lijst = TEGELS or v.tegels_op_schijf()
    alle = []
    for i, (x, y) in enumerate(lijst, 1):
        t = time.perf_counter()
        alle += meet_residu(x, y)
        print(f"[{i}/{len(lijst)}] {x},{y} | {time.perf_counter() - t:.0f} s", flush=True)
    res = pd.DataFrame(alle)
    res.to_csv(RESIDU, index=False)

    model = pd.read_csv(vm.CSV_MODEL).merge(res, on=["x", "y"], how="left")
    goed = model.ok_res == 1
    model[PAR] = model[PAR].fillna(0)
    for p, r in zip(PAR, ["ra_oost", "rb_oost", "ra_noord", "rb_noord"]):
        model.loc[goed, p] = model.loc[goed, p] + model.loc[goed, r]
    model.drop(columns=["ok_res", "ra_oost", "rb_oost", "ra_noord", "rb_noord"]).to_csv(MODEL_V2, index=False)
    print(f"{int(goed.sum())} van {len(model)} blokken verfijnd -> {MODEL_V2}")
    print(res[res.ok_res == 1][["ra_oost", "rb_oost", "ra_noord", "rb_noord"]].describe().round(2))