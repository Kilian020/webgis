"""
verschuiving.py  -  meet per tegel hoeveel de CIR-NDVI moet opschuiven om op de AHN te passen.

Schrijft verschuiving.csv (een regel per tegel) en verschuiving.png (kaart met pijlen) in data/bomen.
Tekens: oost > 0 = de NDVI moet naar het oosten, noord > 0 = de NDVI moet naar het noorden.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bomen_amsterdam as b              # eerst importeren: zet de DLL-paden goed

import random
import time
import warnings

import numpy as np
import rasterio
from rasterio.windows import Window
from scipy.signal import fftconvolve

STEEKPROEF = 40       # aantal willekeurige tegels; None = alle tegels
N = 16                # maximale verschuiving in cellen (16 cellen = 8 m)
MIN_CEL = 20000       # minimaal aantal cellen waarop NDVI en hoogte allebei bekend zijn
CIR_RES = 0.25
CIR_PX = int(round(b.TILE / CIR_RES))        # 4000
CEL = int(round(b.TILE / b.OUT_RES))         # 2000
F = int(round(b.OUT_RES / CIR_RES))          # 2
CIR_MAP = b.DATA / "cir-2023-ortho"
CSV = b.DATA / "bomen" / "verschuiving.csv"
PNG = b.DATA / "bomen" / "verschuiving.png"
CSV.parent.mkdir(parents=True, exist_ok=True)


def cir_index():
    index = []
    for p in sorted(CIR_MAP.rglob("*.tif")):
        with rasterio.open(p) as s:
            index.append((p, s.bounds))
    return index


def ndvi_tegel(index, x, y):
    """Ruwe NDVI (zonder verschuiving) van tegel (x, y) op 0,5 m. NaN = geen beeld."""
    for p, bd in index:
        if bd.left <= x and x + b.TILE <= bd.right and bd.bottom <= y and y + b.TILE <= bd.top:
            break
    else:
        return None, None
    venster = Window(round((x - bd.left) / CIR_RES), round((bd.top - y - b.TILE) / CIR_RES), CIR_PX, CIR_PX)
    with rasterio.open(p) as s:
        nir, rood = s.read([1, 2], window=venster).astype("float32")
    som = nir + rood
    ndvi = np.where(som > 0, (nir - rood) / np.where(som > 0, som, 1), np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return np.nanmean(ndvi.reshape(CEL, F, CEL, F), axis=(1, 3)), p.name


def correlatiekaart(ndvi, h, m_ndvi, m_h):
    """
    Gemaskeerde correlatie tussen NDVI en hoogte voor alle verschuivingen van -N..N cellen (via FFT).
    r[dr + N, dc + N]: correlatie als de NDVI dr rijen naar beneden (zuid) en dc kolommen naar rechts (oost) schuift.
    """
    H, W = ndvi.shape
    a, c = np.where(m_ndvi, ndvi, 0.0), np.where(m_h, h, 0.0)
    ma, mc = m_ndvi.astype(float), m_h.astype(float)
    venster = (slice(H - 1 - N, H + N), slice(W - 1 - N, W + N))

    def k(x, y):
        return fftconvolve(y, x[::-1, ::-1], mode="full")[venster].copy()

    n = k(ma, mc)
    sa, sc, saa, scc, sac = k(a, mc), k(ma, c), k(a * a, mc), k(ma, c * c), k(a, c)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = (sac - sa * sc / n) / np.sqrt((saa - sa * sa / n) * (scc - sc * sc / n))
    r[n < MIN_CEL] = np.nan
    return r, n


def piek(r, n):
    """Beste verschuiving in cellen (met een parabool door de piek voor subcel-nauwkeurigheid)."""
    i, j = np.unravel_index(np.nanargmax(r), r.shape)
    di = dj = 0.0
    if 0 < i < r.shape[0] - 1:
        p, m, q = r[i - 1, j], r[i, j], r[i + 1, j]
        if np.isfinite([p, m, q]).all() and p - 2 * m + q != 0:
            di = 0.5 * (p - q) / (p - 2 * m + q)
    if 0 < j < r.shape[1] - 1:
        p, m, q = r[i, j - 1], r[i, j], r[i, j + 1]
        if np.isfinite([p, m, q]).all() and p - 2 * m + q != 0:
            dj = 0.5 * (p - q) / (p - 2 * m + q)
    return (i - N) + di, (j - N) + dj, r[i, j], n[i, j]


def meet(x, y, index, bereik=None):
    """
    Verschuiving van de NDVI voor tegel (x, y). bereik=(laag, hoog) in m: alleen objecten in dat
    hoogtebereik (tegenover de grond) tellen mee, om te zien of de verschuiving met de hoogte verandert.
    """
    ndvi, cir = ndvi_tegel(index, x, y)
    if ndvi is None:
        return None
    lagen, _ = b.lees_tegel(x, y)
    ndsm = lagen["ndsm_gevuld"]
    gat = lagen["dtm_gat"].filled(1) == 1
    m_h = ~np.ma.getmaskarray(ndsm) & ~gat            # ruwe nDSM: alleen waar de DTM bestond
    h = np.clip(ndsm.filled(0), 0, 20)
    n_hoog = int(((h >= 2.5) & m_h).sum())
    if bereik:
        sig = (h >= bereik[0]) & (h < bereik[1])
        m_h = m_h & (sig | (h < 0.5))
        h = sig.astype(float)
    m_n = np.isfinite(ndvi)
    r, n = correlatiekaart(np.nan_to_num(ndvi), h, m_n, m_h)
    if np.isnan(r).all():
        return None
    dr, dc, best, n_piek = piek(r, n)
    return dict(cir=cir, oost=dc * b.OUT_RES, noord=-dr * b.OUT_RES,
                corr_nul=r[N, N], corr_best=best, n=int(n_piek), n_hoog=n_hoog)


def tegels_op_schijf():
    lijst = []
    for p in sorted(b.LAGEN["ndsm_gevuld"].glob("*_ndsm_gevuld.tif")):
        x, y = p.name.split("_")[:2]
        lijst.append((int(x), int(y)))
    return lijst


def teken():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import pandas as pd

    df = pd.read_csv(CSV)
    df["winst"] = df.corr_best - df.corr_nul
    print(df[["oost", "noord", "winst", "n_hoog"]].describe().round(2))
    print(df.groupby("cir")[["oost", "noord"]].agg(["median", "std", "count"]).round(2))

    fig, ax = plt.subplots(figsize=(11, 8))
    q = ax.quiver(df.x + 500, df.y + 500, df.oost, df.noord, df.winst, angles="xy",
                  scale_units="xy", scale=1 / 150, cmap="viridis", width=0.003)
    ax.quiverkey(q, 0.9, 1.03, 2, "2 m", labelpos="E", coordinates="axes")
    fig.colorbar(q, label="winst in correlatie (hoger = betrouwbaarder)")
    ax.set_aspect("equal")
    ax.set_title("Verschuiving van de CIR-NDVI per tegel (pijl = richting en grootte, 1 m = 150 m op de kaart)")
    fig.savefig(PNG, dpi=150, bbox_inches="tight")
    print("Kaart:", PNG)


if __name__ == "__main__":
    index = cir_index()
    alle = tegels_op_schijf()
    lijst = random.Random(1).sample(alle, min(STEEKPROEF, len(alle))) if STEEKPROEF else alle
    if not CSV.exists():
        CSV.write_text("x,y,cir,oost,noord,corr_nul,corr_best,n,n_hoog\n")
    klaar = {tuple(map(int, regel.split(",")[:2])) for regel in CSV.read_text().splitlines()[1:]}
    with open(CSV, "a") as f:
        for i, (x, y) in enumerate(lijst, 1):
            if (x, y) in klaar:
                continue
            t = time.perf_counter()
            res = meet(x, y, index)
            if res is None:
                print(f"[{i}/{len(lijst)}] {x},{y}: geen meting mogelijk")
                continue
            f.write(f"{x},{y},{res['cir']},{res['oost']:.3f},{res['noord']:.3f},"
                    f"{res['corr_nul']:.4f},{res['corr_best']:.4f},{res['n']},{res['n_hoog']}\n")
            f.flush()
            print(f"[{i}/{len(lijst)}] {x},{y}: {res['oost']:+.2f} m oost, {res['noord']:+.2f} m noord | "
                  f"{res['corr_nul']:.3f} -> {res['corr_best']:.3f} | {time.perf_counter() - t:.0f} s", flush=True)
    teken()