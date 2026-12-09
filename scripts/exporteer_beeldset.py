# TopoLogica · exporteer de beeldset in één keer
# Plak in QGIS: Plugins > Python Console > Show Editor > open dit bestand > Run.
#
# Verwacht: lay-outs waarvan de naam begint met twee cijfers (01_omslag ... 09_slot).
# Per lay-out:
#   1. LinkedIn: hele pagina als PNG (1080 x 1350, x LI_SCHAAL)
#   2. Website: alleen het kaartvenster "kaart" (zonder tekst), 2x scherp
# Daarna: alle LinkedIn-PNG's samen in één PDF voor de carrousel.
# Losse PNG's in de linkedin-map met een nummer ervoor (bijv. 02_recept.png, 09_slot.png)
# gaan ook mee in de PDF, op volgorde van naam.

import os, re
from qgis.core import QgsProject, QgsLayoutExporter, QgsLayoutSize, QgsLayoutPoint, QgsUnitTypes, QgsLayoutItemMap
from qgis.PyQt.QtGui import QPdfWriter, QPainter, QImage, QPageSize
from qgis.PyQt.QtCore import QSizeF, QRectF

UIT_LINKEDIN = r"C:\werk\gis\beeldset\linkedin"
UIT_WEB      = r"C:\werk\code\webgis\docs\img\boomdetectie"
PDF_NAAM     = "TopoLogica_boomdetectie_deel1.pdf"
WEB_SCHAAL   = 2            # 2 = dubbele resolutie voor scherpe beelden op de website
LI_SCHAAL    = 2            # 2 = LinkedIn-PNG op 2160 x 2700: scherpere tekst, LinkedIn schaalt zelf terug
WEB_HOUD     = {"kaart", "inzoom"}   # deze items blijven staan in de webversie (verder alleen lijnen)

os.makedirs(UIT_LINKEDIN, exist_ok=True)
os.makedirs(UIT_WEB, exist_ok=True)
beheer = QgsProject.instance().layoutManager()
layouts = sorted([l for l in beheer.printLayouts() if re.match(r"^\d\d", l.name())], key=lambda l: l.name())
if not layouts:
    raise Exception("Geen lay-outs gevonden die met twee cijfers beginnen (bijv. 03_ndsm_v1).")

pngs = []
for lay in layouts:
    naam = re.sub(r"[^\w\-]+", "_", lay.name())
    # 1. LinkedIn: hele pagina
    inst = QgsLayoutExporter.ImageExportSettings(); inst.dpi = 96 * LI_SCHAAL
    pad = os.path.join(UIT_LINKEDIN, naam + ".png")
    res = QgsLayoutExporter(lay).exportToImage(pad, inst)
    print(("OK   " if res == 0 else "FOUT ") + "linkedin  " + pad)
    pngs.append(pad)

    # 2. Website: kopie van de lay-out, alleen de kaart, pagina = kaartvenster
    kaart = lay.itemById("kaart")
    if not isinstance(kaart, QgsLayoutItemMap):
        print("     (geen kaartvenster 'kaart' in %s: geen webversie)" % lay.name()); continue
    web = lay.clone()
    wk = web.itemById("kaart")
    for it in list(web.items()):
        if not hasattr(it, "id") or it.type() == 65638: continue  # pagina's overslaan
        if it.id() in WEB_HOUD or it.type() == 65645: continue     # 65645 = polylijn (inzoomlijnen)
        if it.isVisible() is False and it.id() not in WEB_HOUD: continue
        web.removeLayoutItem(it)
    x0, y0 = wk.positionWithUnits().x(), wk.positionWithUnits().y()
    sz = wk.sizeWithUnits()
    for it in list(web.items()):                      # alles mee verschuiven naar linksboven
        if hasattr(it, "positionWithUnits") and it.type() != 65638:
            p = it.positionWithUnits()
            it.attemptMove(QgsLayoutPoint(p.x() - x0, p.y() - y0, p.units()))
    web.pageCollection().page(0).setPageSize(QgsLayoutSize(sz.width(), sz.height(), sz.units()))
    inst2 = QgsLayoutExporter.ImageExportSettings(); inst2.dpi = 96 * WEB_SCHAAL
    pad2 = os.path.join(UIT_WEB, naam + ".png")
    res2 = QgsLayoutExporter(web).exportToImage(pad2, inst2)
    print(("OK   " if res2 == 0 else "FOUT ") + "website   " + pad2)

# 3. Carrousel-PDF: alle genummerde PNG's in de map (lay-outs + losse beelden), op naam
pngs = sorted(os.path.join(UIT_LINKEDIN, f) for f in os.listdir(UIT_LINKEDIN)
              if re.match(r"^\d\d.*\.png$", f, re.I))
print("     carrousel: " + ", ".join(os.path.basename(f) for f in pngs))
pdf_pad = os.path.join(UIT_LINKEDIN, PDF_NAAM)
w = QPdfWriter(pdf_pad); w.setResolution(96 * LI_SCHAAL)
w.setPageSize(QPageSize(QSizeF(1080 / 96 * 25.4, 1350 / 96 * 25.4), QPageSize.Millimeter))
try:
    from qgis.PyQt.QtCore import QMarginsF; w.setPageMargins(QMarginsF(0, 0, 0, 0))
except Exception: pass
p = QPainter(w)
for i, png in enumerate(pngs):
    if i: w.newPage()
    p.drawImage(QRectF(0, 0, w.width(), w.height()), QImage(png))
p.end()
print("OK   carrousel " + pdf_pad)
