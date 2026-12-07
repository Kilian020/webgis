# TopoLogica stijlpakket (richting A · Veldwerk Limoen)

`style.json` is de bron. De andere bestanden zijn daarvan afgeleid. Verander je een kleur, pas hem dan eerst in `style.json` aan en daarna in de andere bestanden.

## Bestanden
- `style.json`: kleuren, groenlagen, kaartkleuren, lettertypen en regels.
- `topologica.css`: CSS-variabelen en basisstijl voor je website.
- `topologica.mplstyle`: matplotlib-stijl voor je Python-figuren.
- `topologica.gpl`: kleurenpalet voor QGIS.
- `logo/`: logo, beeldmerk en iconen (zie Logo hieronder).

## Website
Zet in de `<head>` van elke pagina:

    <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;700&family=JetBrains+Mono:wght@400;700&display=swap">
    <link rel="stylesheet" href="topologica.css">

Gebruik daarna de variabelen, bijvoorbeeld `color: var(--tl-bomen)`.

## matplotlib

    import matplotlib.pyplot as plt
    plt.style.use("topologica.mplstyle")

Het lettertype Space Grotesk moet op je computer geïnstalleerd zijn (Google Fonts). Anders valt matplotlib terug op DejaVu Sans.

## QGIS
1. Installeer Space Grotesk en JetBrains Mono (Google Fonts) op je computer en herstart QGIS.
2. Importeer het palet: Instellingen > Opties > Kleuren > Importeren, kies `topologica.gpl`. De kleuren verschijnen daarna in elke kleurkiezer.
3. Voor kaartlagen: bomen `#9BE04A`, struiken `#4FA85A`, gras `#2F7245`. Gebruik in lay-outkaarten Space Grotesk voor titels en JetBrains Mono voor cijfers.

## Regels
- Limoen alleen met zwarte tekst erop.
- Groen altijd in drie lagen: bomen (hoog), struiken (laag), gras (maaiveld).
- Signaalroze alleen voor uitzonderingen.

## Logo
In de map `logo/`:
- `TopoLogica-logo-donker.svg` / `-licht.svg`: beeldmerk + woordmerk. Donker voor de website en LinkedIn, licht voor het portfolio en documenten.
- `TopoLogica-beeldmerk-donker.svg` / `-licht.svg`: alleen de bol.
- `TopoLogica-icoon.svg`, `favicon-32.png`, `apple-touch-icon-180.png`: website-iconen.
- `TopoLogica-profielfoto-800.png`: LinkedIn-profielfoto.
- `*-1600.png`: logo's als afbeelding, voor Word of PowerPoint.

Het woordmerk is omgezet naar vormen, dus het lettertype hoeft niet geïnstalleerd te zijn. Gebruik het logo niet kleiner dan 24 px hoog; daaronder alleen het icoon.
