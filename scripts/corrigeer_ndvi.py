"""
corrigeer_ndvi.py  -  maakt per tegel een NDVI die op de AHN past, met een verschuiving per cel:
    dx = a_oost + b_oost * h      (m, oost > 0 = NDVI moet naar het oosten)
    dy = a_noord + b_noord * h    (m, noord > 0 = NDVI moet naar het noorden)
met h = hoogte van de cel uit de nDSM, en a en b per blok van 500 m uit verschuiving_model_ingevuld.csv.

Schrijft data/bomen/ndvi_gecorrigeerd/{x}_{y}_ndvi.tif. Daarna controle(): meet opnieuw per hoogteband;
de verschuiving moet dan rond 0 liggen.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verschuiving as v
import verschuiving_model as vm
import bomen_amsterdam as b

import time
import warnings

import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import Window
from scipy.ndimage import map_coordinates

# --- instellingen -----------------------------------------------------------------------------
TEGELS = TEGELS = [(130000, 481000), (128000, 480000), (118000, 492000), (132000, 477000), (129000, 482000),
          (135000, 480000), (124000, 480000),
          (118000, 487000), (115000, 486000), (122000, 485000), (128000, 485000)]
CONTROLE = True                                                    # na het maken opnieuw meten (alleen bij TEGELS-lijst)
RAND_M = 20                                                        # extra rand om de tegel (m), voor de verschuiving
# ----------------------------------------------------------------------------------------------

ROND = 2     # 1 = eerste correctie (model uit verschuiving_model); 2 = verfijnd model (v2)
UIT = b.DATA / "bomen" / ("ndvi_gecorrigeerd" if ROND == 1 else "ndvi_gecorrigeerd_v2")
MODEL = vm.CSV_MODEL if ROND == 1 else b.DATA / "bomen" / "verschuiving_model_v2.csv"
UIT.mkdir(parents=True, exist_ok=True)
RAND = int(RAND_M / b.OUT_RES)                      # cellen rand op 0,5 m (40)
PAR = ["a_oost", "b_oost", "a_noord", "b_noord"]


def ndvi_met_rand(index, x, y):
    """Ruwe NDVI op 0,5 m voor tegel plus rand. Buiten het CIR-bestand = NaN."""
    for p, bd in index:
        if bd.left <= x and x + b.TILE <= bd.right and bd.bottom <= y and y + b.TILE <= bd.top:
            break
    else:
        return None
    px = int(round((b.TILE + 2 * RAND_M) / v.CIR_RES))
    venster = Window(round((x - RAND_M - bd.left) / v.CIR_RES),
                     round((bd.top - (y + b.TILE + RAND_M)) / v.CIR_RES), px, px)
    with rasterio.open(p) as s:
        nir, rood = s.read([1, 2], window=venster, boundless=True, fill_value=0).astype("float32")
    som = nir + rood
    ndvi = np.where(som > 0, (nir - rood) / np.where(som > 0, som, 1), np.nan)
    n = px // v.F
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return np.nanmean(ndvi.reshape(n, v.F, n, v.F), axis=(1, 3))


def parameters_tegel(model, x, y):
    """4 rasters (a_oost, b_oost, a_noord, b_noord) van 2000 x 2000 cellen uit de blokken van deze tegel."""
    uit = np.zeros((4, v.CEL, v.CEL), "float32")
    for bx in range(0, b.TILE, vm.BLOK):
        for by in range(0, b.TILE, vm.BLOK):
            rij = model[(model.x == x + bx) & (model.y == y + by)]
            waarden = rij[PAR].iloc[0].to_numpy(float) if len(rij) else np.full(4, np.nan)
            if np.isnan(waarden).any():
                print(f"  LET OP: geen parameters voor blok {x + bx},{y + by}; verschuiving 0 gebruikt")
                waarden = np.zeros(4)
            r0, c0 = (b.TILE - by - vm.BLOK) * 2, bx * 2
            uit[:, r0:r0 + vm.BL, c0:c0 + vm.BL] = waarden[:, None, None]
    return uit


def maak_tegel(index, model, x, y):
    doel = UIT / f"{x}_{y}_ndvi.tif"
    if doel.exists():
        return True
    ruw = ndvi_met_rand(index, x, y)
    if ruw is None:
        return False
    lagen, transform = b.lees_tegel(x, y)
    h = np.clip(lagen["ndsm_gevuld"].filled(0), 0, 20)
    a_o, b_o, a_n, b_n = parameters_tegel(model, x, y)
    dx, dy = a_o + b_o * h, a_n + b_n * h             # meter
    rij, kol = np.mgrid[0:v.CEL, 0:v.CEL].astype("float32")
    # De waarde op positie p komt van p - d: noord > 0 betekent bron zuidelijker = hogere rijindex
    bron_r = rij + dy / b.OUT_RES + RAND
    bron_k = kol - dx / b.OUT_RES + RAND
    geldig = np.isfinite(ruw)
    waarde = map_coordinates(np.where(geldig, ruw, 0).astype("float32"), [bron_r, bron_k], order=1, mode="nearest")
    gewicht = map_coordinates(geldig.astype("float32"), [bron_r, bron_k], order=1, mode="nearest")
    with np.errstate(divide="ignore", invalid="ignore"):
        ndvi = np.where(gewicht > 0.99, waarde / gewicht, b.NODATA).astype("float32")
    with rasterio.open(doel, "w", driver="GTiff", height=v.CEL, width=v.CEL, count=1, dtype="float32",
                       crs="EPSG:28992", transform=transform, nodata=b.NODATA, compress="deflate") as dst:
        dst.write(ndvi, 1)
    return True


def controle(x, y):
    """Meet de verschuiving opnieuw op de gecorrigeerde NDVI, per hoogteband (hele tegel). Moet rond 0 liggen."""
    with rasterio.open(UIT / f"{x}_{y}_ndvi.tif") as s:
        ndvi = s.read(1)
    ndvi = np.where(ndvi == b.NODATA, np.nan, ndvi)
    lagen, _ = b.lees_tegel(x, y)
    ndsm = lagen["ndsm_gevuld"]
    gat = lagen["dtm_gat"].filled(1) == 1
    m_basis = ~np.ma.getmaskarray(ndsm) & ~gat
    h = np.clip(ndsm.filled(0), 0, 20)
    print(f"\nControle tegel {x},{y} (na correctie)")
    print(f"{'band (m)':>10} {'oost':>7} {'noord':>7} {'winst':>7}")
    for lo, hi in vm.BANDEN:
        r = vm.meet_band(ndvi, h, m_basis, lo, hi)
        if r:
            print(f"{lo:>4}-{hi:<5} {r['oost']:7.2f} {r['noord']:7.2f} {r['winst']:7.3f}")


if __name__ == "__main__":
    model = pd.read_csv(MODEL)
    index = v.cir_index()
    lijst = TEGELS or v.tegels_op_schijf()
    for i, (x, y) in enumerate(lijst, 1):
        t = time.perf_counter()
        if not maak_tegel(index, model, x, y):
            print(f"[{i}/{len(lijst)}] {x},{y}: geen CIR-beeld")
            continue
        print(f"[{i}/{len(lijst)}] {x},{y} | {time.perf_counter() - t:.0f} s", flush=True)
    if TEGELS and CONTROLE:
        for x, y in TEGELS:
            controle(x, y)