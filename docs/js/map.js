// ---------- Instellingen ----------------------------------------------------
// Donkere basemap: CARTO Dark Matter vraagt sinds kort een gratis sleutel
// (aanvragen via https://carto.com/basemaps/apikey). Plak die hieronder.
// Blijft hij leeg, dan gebruikt de kaart OpenStreetMap-tegels die met CSS
// donker worden gemaakt, zodat de pagina zonder sleutel ook werkt.
const CARTO_SLEUTEL = 'cb1_5j2g_1_424bde7b1a2a35aced053d6c';

// Kleurenreeks voor bouwperioden: oud (donker teal) naar nieuw (licht teal).
// Teal is de tweede kleur uit style.json; groen blijft gereserveerd voor vegetatie.
const PERIODES = [
  { label: '< 1700',    kleur: '#1B6B66' },
  { label: '1700-1849', kleur: '#238882' },
  { label: '1850-1919', kleur: '#2BA39B' },
  { label: '1920-1944', kleur: '#52BDB5' },
  { label: '1945-1974', kleur: '#7DD3CC' },
  { label: '1975-1999', kleur: '#A8E6E1' },
  { label: '2000+',     kleur: '#D3F5F2' },
];
const KLEUR_PER_PERIODE = Object.fromEntries(PERIODES.map(p => [p.label, p.kleur]));

const RAND = '#0E1210';        // achtergrond: dunne donkere rand om elk pand
const MARKERING = '#EAF1EC';   // tekstkleur: rand van het pand onder de muis

// ---------- Kaart en basemap ------------------------------------------------
const map = L.map('map').setView([52.3737, 4.8995], 17);

const osmLink = '<a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>-bijdragers';

if (CARTO_SLEUTEL) {
  L.tileLayer(
    `https://basemaps.cartocdn.com/rastertiles/dark_all/{z}/{x}/{y}{r}.png?key=${CARTO_SLEUTEL}`,
    {
      attribution: `&copy; ${osmLink}, &copy; <a href="https://carto.com/attributions">CARTO</a>`,
      maxNativeZoom: 18,
      maxZoom: 20,
    }
  ).addTo(map);
} else {
  map.getContainer().classList.add('tl-osm-donker');
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: `&copy; ${osmLink}`,
    maxZoom: 19,
  }).addTo(map);
}

// ---------- Hulpfuncties ----------------------------------------------------
const esc = s => String(s).replace(/[&<>"']/g, c => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));

const kleurVan = p => KLEUR_PER_PERIODE[p.periode] || p.kleur || '#2BA39B';

const stijl = f => ({
  color: RAND, weight: 0.6,
  fillColor: kleurVan(f.properties), fillOpacity: 0.9,
});

function maakLegenda(aantallen) {
  const legenda = L.control({ position: 'bottomleft' });
  legenda.onAdd = () => {
    const div = L.DomUtil.create('div', 'legenda');
    div.innerHTML = '<h2>Bouwperiode</h2>' + PERIODES.map(p => (
      `<div class="rij"><i style="background:${p.kleur}"></i>` +
      `<span>${esc(p.label)}</span>` +
      `<span class="aantal">${aantallen[p.label] || 0}</span></div>`
    )).join('');
    L.DomEvent.disableClickPropagation(div);
    return div;
  };
  return legenda;
}

// ---------- Data ------------------------------------------------------------
fetch('data/panden.geojson')
  .then(r => r.json())
  .then(data => {
    const aantallen = {};
    data.features.forEach(f => {
      const periode = f.properties.periode;
      aantallen[periode] = (aantallen[periode] || 0) + 1;
    });

    const laag = L.geoJSON(data, {
      style: stijl,
      onEachFeature: (f, layer) => {
        const p = f.properties;
        layer.bindPopup(
          `<div class="popup-groot">${esc(p.bouwjaar)}</div>` +
          `<div class="popup-regel">Periode: ${esc(p.periode)}</div>` +
          `<div class="popup-regel">Oppervlakte: <span class="tl-cijfer">${esc(p.oppervlakte_m2)}</span> m²</div>`
        );
        layer.on({
          mouseover: e => e.target.setStyle({ color: MARKERING, weight: 2 }).bringToFront(),
          mouseout: e => laag.resetStyle(e.target),
        });
      },
    }).addTo(map);

    map.fitBounds(laag.getBounds(), { padding: [20, 20] });
    maakLegenda(aantallen).addTo(map);
  });
