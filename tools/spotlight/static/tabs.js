// Tabs for the overview: one part of the kit on screen at a time. Without this
// script every part simply shows, one under the other, and everything works.
(function () {
  var root = document.querySelector('[data-tabs]');
  if (!root) return;
  var tabs = root.querySelectorAll('[data-tab]');
  var panels = root.querySelectorAll('[data-panel]');
  var form = root.querySelector('form#overview');

  function show(name, keep) {
    var known = false;
    Array.prototype.forEach.call(panels, function (panel) { if (panel.getAttribute('data-panel') === name) known = true; });
    if (!known) name = tabs[0].getAttribute('data-tab');
    Array.prototype.forEach.call(tabs, function (tab) {
      var on = tab.getAttribute('data-tab') === name;
      tab.setAttribute('aria-selected', on ? 'true' : 'false');
      tab.tabIndex = on ? 0 : -1;
    });
    var inForm = false;
    Array.prototype.forEach.call(panels, function (panel) {
      var on = panel.getAttribute('data-panel') === name;
      panel.hidden = !on;
      if (on && form && form.contains(panel)) inForm = true;
    });
    if (form) form.hidden = !inForm; // the confirm bar belongs to the form's own tabs
    if (keep && window.history && history.replaceState) history.replaceState(null, '', '#' + name);
  }

  root.classList.add('is-tabbed');
  Array.prototype.forEach.call(tabs, function (tab, at) {
    tab.addEventListener('click', function () { show(tab.getAttribute('data-tab'), true); });
    tab.addEventListener('keydown', function (event) {
      if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
      var next = tabs[(at + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
      show(next.getAttribute('data-tab'), true);
      next.focus();
    });
  });
  // A field that must be filled, on a tab that is not showing: go to it, or
  // the browser refuses the form and says nothing.
  if (form) {
    form.addEventListener('invalid', function (event) {
      var panel = event.target.closest('[data-panel]');
      if (panel && panel.hidden) show(panel.getAttribute('data-panel'), true);
    }, true);
  }
  window.addEventListener('hashchange', function () { show((window.location.hash || '').slice(1), false); });
  show((window.location.hash || '').slice(1) || tabs[0].getAttribute('data-tab'), false);
})();
