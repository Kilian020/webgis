"""
maak_v2.py  -  bouwt verschuiving_model_v2.csv opnieuw op uit verschuiving_model_residu.csv.
De rest wordt alleen opgeteld als ze plausibel klein is (ruis geeft vaak tientallen meters).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verschuiving_model as vm
import bomen_amsterdam as b

import numpy as np
import pandas as pd

MAX_REST = 4.0      # m, gemeten op 5 en 15 m hoogte
PAR = ["a_oost", "b_oost", "a_noord", "b_noord"]
RESIDU = b.DATA / "bomen" / "verschuiving_model_residu.csv"
MODEL_V2 = b.DATA / "bomen" / "verschuiving_model_v2.csv"

res = pd.read_csv(RESIDU)
model = pd.read_csv(vm.CSV_MODEL).merge(res, on=["x", "y"], how="left")
model[PAR] = model[PAR].fillna(0)

rest = np.zeros(len(model))
for h in (5, 15):
    dx = model.ra_oost + model.rb_oost * h
    dy = model.ra_noord + model.rb_noord * h
    rest = np.maximum(rest, np.hypot(dx, dy).fillna(0))
meetbaar = model.ok_res == 1
klein = meetbaar & (rest <= MAX_REST)
print(f"{int(meetbaar.sum())} blokken met meetbare rest; {int(klein.sum())} toegepast, "
      f"{int((meetbaar & ~klein).sum())} verworpen (rest > {MAX_REST} m)")

for p, r in zip(PAR, ["ra_oost", "rb_oost", "ra_noord", "rb_noord"]):
    model.loc[klein, p] = model.loc[klein, p] + model.loc[klein, r]
model.drop(columns=["ok_res", "ra_oost", "rb_oost", "ra_noord", "rb_noord"]).to_csv(MODEL_V2, index=False)

toegepast = model[klein]
print(f"Rest die is opgeteld: a_noord {res.loc[klein.values, 'ra_noord'].abs().median():.2f} m (mediaan van |a|)")
print("Klaar ->", MODEL_V2)