"""
ndsm_ruw_uitsnede.py  -  de nDSM v1 (puur DSM - DTM, MET gaten) voor een uitsnede, naast de nDSM v2 (opgevulde DTM).

Gebruikt de tegels die bomen_amsterdam.py al heeft gemaakt, dus er hoeft niets te worden gedownload:
  ruwe nDSM = ndsm_gevuld op de cellen waar de DTM bestond (dtm_gat == 0); overal waar de DTM ontbrak: geen waarde.
Voor een eerlijke vergelijking schrijft het script ook de gevulde nDSM (v2) voor exact dezelfde uitsnede.

Schrijft naar data/bomen/ndsm_uitsnede/:
  {NAAM}_ndsm_v1_ruw.tif      nDSM met gaten (nodata = -9999)
  {NAAM}_ndsm_v2_gevuld.tif   nDSM met opgevulde DTM (zelfde raster)
  {NAAM}_dtm_gat.tif          1 = DTM ontbrak (waar v1 leeg is en v2 afgeleid)
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bomen_amsterdam as b                 # eerst importeren: zet de DLL-paden goed

import numpy as np
import rasterio
from rasterio.transform import from_origin

# --- instellingen -----------------------------------------------------------------------------
NAAM = "surinameplein"
# Uitsnede in RD New (m), ruimer dan het kaartbeeld (118421,485242 - 118994,485886) zodat de layout zeker vol is
X0, X1 = 118300, 119100
Y0, Y1 = 485100, 486000
# ----------------------------------------------------------------------------------------------

UIT = b.DATA / "bomen" / "ndsm_uitsnede"


def maak_uitsnede(x0=X0, x1=X1, y0=Y0, y1=Y1, naam=NAAM, uit=UIT):
    uit.mkdir(parents=True, exist_ok=True)
    res = b.OUT_RES
    breed, hoog = round((x1 - x0) / res), round((y1 - y0) / res)
    v2 = np.full((hoog, breed), b.NODATA, "float32")
    gat = np.full((hoog, breed), 255, "uint8")                    # 255 = geen tegel / geen gegevens
    tx0, ty0 = int(x0 // b.TILE * b.TILE), int(y0 // b.TILE * b.TILE)
    for tx in range(tx0, x1, b.TILE):
        for ty in range(ty0, y1, b.TILE):
            if not b.klaar(tx, ty):
                print(f"LET OP: tegel {tx},{ty} bestaat niet (draai eerst bomen_amsterdam.py); dit deel blijft leeg")
                continue
            lagen, _ = b.lees_tegel(tx, ty)
            n = lagen["ndsm_gevuld"].astype("float32").filled(b.NODATA)
            g = lagen["dtm_gat"].filled(255).astype("uint8")
            # overlap tussen tegel en uitsnede (in m, daarna in cellen)
            ax0, ax1 = max(x0, tx), min(x1, tx + b.TILE)
            ay0, ay1 = max(y0, ty), min(y1, ty + b.TILE)
            if ax1 <= ax0 or ay1 <= ay0:
                continue
            c0, c1 = round((ax0 - x0) / res), round((ax1 - x0) / res)
            r0, r1 = round((y1 - ay1) / res), round((y1 - ay0) / res)           # rij 0 = noordkant
            tc0, tc1 = round((ax0 - tx) / res), round((ax1 - tx) / res)
            tr0, tr1 = round((ty + b.TILE - ay1) / res), round((ty + b.TILE - ay0) / res)
            v2[r0:r1, c0:c1] = n[tr0:tr1, tc0:tc1]
            gat[r0:r1, c0:c1] = g[tr0:tr1, tc0:tc1]
    ruw = np.where((gat == 0) & (v2 != b.NODATA), v2, b.NODATA).astype("float32")
    transform = from_origin(x0, y1, res, res)
    for suffix, a, nodata in (("ndsm_v1_ruw", ruw, b.NODATA), ("ndsm_v2_gevuld", v2, b.NODATA), ("dtm_gat", gat, 255)):
        b.schrijf(uit / f"{naam}_{suffix}.tif", a, transform, nodata)
    totaal = (gat != 255).sum()
    print(f"Uitsnede {x1 - x0} x {y1 - y0} m ({breed} x {hoog} cellen)")
    print(f"  v1 (met gaten): {100 * (ruw == b.NODATA).sum() / totaal:.1f}% zonder waarde")
    print(f"  v2 (gevuld):    {100 * (v2 == b.NODATA).sum() / totaal:.1f}% zonder waarde")
    print(f"  DTM ontbrak in {100 * (gat == 1).sum() / totaal:.1f}% van de cellen")
    print("Klaar ->", uit)
    return ruw, v2, gat


if __name__ == "__main__":
    maak_uitsnede()