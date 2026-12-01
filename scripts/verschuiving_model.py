"""
verschuiving_model.py  -  meet per blok van 500 m hoe de CIR-NDVI verschuift, per hoogteband,
en past daar een lijn door:  verschuiving(h) = a + b * h   (h = hoogte van het object in m).

Schrijft data/bomen/verschuiving_model.csv (meting per blok) en verschuiving_model_ingevuld.csv
(a en b per blok, onbetrouwbare blokken ingevuld vanuit de buren), plus een controlekaart.
Tekens zoals eerder: oost > 0 = NDVI moet naar het oosten, noord > 0 = NDVI moet naar het noorden.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verschuiving as v                 # importeert ook bomen_amsterdam (DLL-paden)
import bomen_amsterdam as b

import csv
import time

import numpy as np

# --- instellingen -----------------------------------------------------------------------------
TEGELS = None
BLOK = 500                                  # meter
BANDEN = [(2.5, 6), (6, 10), (10, 40)]      # hoogtebanden in m
MIN_WINST = 0.02                            # minimale winst in correlatie voor een betrouwbare band
MIN_SIG = 15000                             # minimaal aantal cellen in de band (15000 cellen = 3750 m2)
MIN_SPREIDING = 3.0                         # gemiddelde hoogte van de banden moet minstens 3 m uit elkaar liggen
BUREN, MAX_AFSTAND = 3, 3000                # invullen: mediaan van de 3 dichtstbijzijnde betrouwbare blokken, max 3 km
# ----------------------------------------------------------------------------------------------

CSV_METING = b.DATA / "bomen" / "verschuiving_model.csv"
CSV_MODEL = b.DATA / "bomen" / "verschuiving_model_ingevuld.csv"
PNG = b.DATA / "bomen" / "verschuiving_model.png"
BL = int(BLOK / b.OUT_RES)                  # cellen per blokzijde (1000)

KOLOMMEN = ["x", "y", "cir"]
for i in range(1, len(BANDEN) + 1):
    KOLOMMEN += [f"oost{i}", f"noord{i}", f"winst{i}", f"n{i}", f"h{i}"]
KOLOMMEN += ["ok", "a_oost", "b_oost", "a_noord", "b_noord"]


def meet_band(ndvi, h, m_basis, lo, hi):
    """Verschuiving voor objecten tussen lo en hi m in dit blok. Geeft None als er te weinig cellen zijn."""
    sig = (h >= lo) & (h < hi) & m_basis
    n_sig = int(sig.sum())
    if n_sig < MIN_SIG:
        return None
    m_h = m_basis & (sig | (h < 0.5))
    m_n = np.isfinite(ndvi)
    r, n = v.correlatiekaart(np.nan_to_num(ndvi), sig.astype(float), m_n, m_h)
    if np.isnan(r).all():
        return None
    dr, dc, best, _ = v.piek(r, n)
    return dict(oost=dc * b.OUT_RES, noord=-dr * b.OUT_RES, winst=best - r[v.N, v.N],
                n=n_sig, h=float(h[sig].mean()))


def pas_lijn(resultaten):
    """Gewogen lijn d = a + b*h door de betrouwbare banden. Geeft (ok, a_oost, b_oost, a_noord, b_noord)."""
    goed = [r for r in resultaten if r and r["winst"] >= MIN_WINST]
    if len(goed) < 2:
        return 0, np.nan, np.nan, np.nan, np.nan
    h = np.array([r["h"] for r in goed])
    if h.max() - h.min() < MIN_SPREIDING:
        return 0, np.nan, np.nan, np.nan, np.nan
    w = np.array([r["winst"] for r in goed])
    b_n, a_n = np.polyfit(h, [r["noord"] for r in goed], 1, w=w)
    b_o, a_o = np.polyfit(h, [r["oost"] for r in goed], 1, w=w)
    return 1, a_o, b_o, a_n, b_n


def meet_tegel(index, x, y):
    ndvi, cir = v.ndvi_tegel(index, x, y)
    if ndvi is None:
        return []
    lagen, _ = b.lees_tegel(x, y)
    ndsm = lagen["ndsm_gevuld"]
    gat = lagen["dtm_gat"].filled(1) == 1
    m_basis_t = ~np.ma.getmaskarray(ndsm) & ~gat
    h_t = np.clip(ndsm.filled(0), 0, 20)
    rijen = []
    for bx in range(0, b.TILE, BLOK):
        for by in range(0, b.TILE, BLOK):
            r0, c0 = (b.TILE - by - BLOK) * 2, bx * 2           # rij 0 = noordkant
            sl = (slice(r0, r0 + BL), slice(c0, c0 + BL))
            res = [meet_band(ndvi[sl], h_t[sl], m_basis_t[sl], lo, hi) for lo, hi in BANDEN]
            ok, a_o, b_o, a_n, b_n = pas_lijn(res)
            rij = dict(x=x + bx, y=y + by, cir=cir, ok=ok, a_oost=a_o, b_oost=b_o, a_noord=a_n, b_noord=b_n)
            for i, r in enumerate(res, 1):
                for k in ("oost", "noord", "winst", "n", "h"):
                    rij[f"{k}{i}"] = r[k] if r else np.nan
            rijen.append(rij)
    return rijen


def vul_in():
    """a en b voor alle blokken: eigen waarde als betrouwbaar, anders mediaan van de dichtstbijzijnde betrouwbare blokken."""
    import pandas as pd
    df = pd.read_csv(CSV_METING)
    goed = df[df.ok == 1]
    if goed.empty:
        print("Geen enkel betrouwbaar blok; niets in te vullen.")
        return df
    px, py = goed.x.to_numpy() + BLOK / 2, goed.y.to_numpy() + BLOK / 2
    par = goed[["a_oost", "b_oost", "a_noord", "b_noord"]].to_numpy()
    bron, uit = [], []
    for _, r in df.iterrows():
        if r.ok == 1:
            bron.append("eigen")
            uit.append(r[["a_oost", "b_oost", "a_noord", "b_noord"]].to_numpy(float))
            continue
        d = np.hypot(px - (r.x + BLOK / 2), py - (r.y + BLOK / 2))
        idx = np.argsort(d)[:BUREN]
        idx = idx[d[idx] <= MAX_AFSTAND]
        if len(idx) == 0:
            bron.append("geen")
            uit.append(np.full(4, np.nan))
        else:
            bron.append(f"buren({len(idx)})")
            uit.append(np.median(par[idx], axis=0))
    df["bron"] = bron
    df[["a_oost", "b_oost", "a_noord", "b_noord"]] = np.array(uit)
    df.to_csv(CSV_MODEL, index=False)
    print(df.bron.value_counts().to_string())
    return df


def teken(df):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, assen = plt.subplots(1, 2, figsize=(15, 7))
    for ax, kol, titel in zip(assen, ("a_noord", "b_noord"),
                              ("a: vaste verschuiving noord (m)", "b: extra verschuiving noord per m hoogte")):
        sc = ax.scatter(df.x + BLOK / 2, df.y + BLOK / 2, c=df[kol], s=60, cmap="RdBu_r",
                        vmin=-np.nanmax(np.abs(df[kol])), vmax=np.nanmax(np.abs(df[kol])),
                        edgecolors=np.where(df.ok == 1, "black", "none"))
        fig.colorbar(sc, ax=ax)
        ax.set_aspect("equal")
        ax.set_title(titel + "  (zwarte rand = eigen meting)")
    fig.savefig(PNG, dpi=130, bbox_inches="tight")
    print("Kaart:", PNG)


if __name__ == "__main__":
    index = v.cir_index()
    lijst = TEGELS or v.tegels_op_schijf()
    if not CSV_METING.exists():
        with open(CSV_METING, "w", newline="") as f:
            csv.DictWriter(f, KOLOMMEN).writeheader()
    with open(CSV_METING, newline="") as f:
        klaar = {(int(r["x"]), int(r["y"])) for r in csv.DictReader(f)}
    with open(CSV_METING, "a", newline="") as f:
        w = csv.DictWriter(f, KOLOMMEN)
        for i, (x, y) in enumerate(lijst, 1):
            if (x, y) in klaar:
                continue
            t = time.perf_counter()
            rijen = meet_tegel(index, x, y)
            if not rijen:
                print(f"[{i}/{len(lijst)}] {x},{y}: geen CIR-beeld")
                continue
            w.writerows(rijen)
            f.flush()
            ok = sum(r["ok"] for r in rijen)
            print(f"[{i}/{len(lijst)}] {x},{y}: {ok}/{len(rijen)} blokken betrouwbaar | "
                  f"{time.perf_counter() - t:.0f} s", flush=True)
    df = vul_in()
    teken(df)
    print(df[df.ok == 1][["a_oost", "b_oost", "a_noord", "b_noord"]].describe().round(2))