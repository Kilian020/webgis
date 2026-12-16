// Stappen-slider voor de projectpagina: tabs, vorige/volgende, pijltjestoetsen en swipen.
(function () {
  var root = document.querySelector('[data-stappen]');
  if (!root) return;
  var tabs = Array.prototype.slice.call(root.querySelectorAll('[role="tab"]'));
  var panels = tabs.map(function (t) { return document.getElementById(t.getAttribute('aria-controls')); });
  var vorige = root.querySelector('.stap-vorige');
  var volgende = root.querySelector('.stap-volgende');
  var teller = root.querySelector('.stap-teller');
  var huidig = 0;

  function toon(i, focus) {
    if (i < 0 || i >= tabs.length) return;
    huidig = i;
    tabs.forEach(function (t, n) {
      var actief = n === i;
      t.setAttribute('aria-selected', actief ? 'true' : 'false');
      t.tabIndex = actief ? 0 : -1;
      panels[n].hidden = !actief;
    });
    if (focus) tabs[i].focus();
    tabs[i].scrollIntoView({ block: 'nearest', inline: 'nearest' });
    var en = document.documentElement.lang === 'en';
    teller.textContent = (en ? 'Step ' : 'Stap ') + (i + 1) + (en ? ' of ' : ' van ') + tabs.length;
    vorige.disabled = i === 0;
    volgende.disabled = i === tabs.length - 1;
    // volgende afbeelding alvast laden
    var nxt = panels[i + 1] && panels[i + 1].querySelector('img');
    if (nxt) nxt.loading = 'eager';
  }

  tabs.forEach(function (t, n) {
    t.addEventListener('click', function () { toon(n); });
    t.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowRight') { e.preventDefault(); toon(Math.min(n + 1, tabs.length - 1), true); }
      if (e.key === 'ArrowLeft')  { e.preventDefault(); toon(Math.max(n - 1, 0), true); }
    });
  });
  vorige.addEventListener('click', function () { toon(huidig - 1); });
  volgende.addEventListener('click', function () { toon(huidig + 1); });

  // swipen op het kaartbeeld
  var startX = null;
  root.addEventListener('touchstart', function (e) {
    if (e.target.closest('.stap-beeld')) startX = e.touches[0].clientX;
  }, { passive: true });
  root.addEventListener('touchend', function (e) {
    if (startX === null) return;
    var dx = e.changedTouches[0].clientX - startX;
    if (Math.abs(dx) > 50) toon(huidig + (dx < 0 ? 1 : -1));
    startX = null;
  });

  toon(0);
})();
