// A post's length as it is typed, counted the way its platform counts it.
// The same sums as spotlight/counts.py: keep the two in step.
(function () {
  var LIMITS = { x: 280, bluesky: 300, linkedin: 3000 };
  var URL_WEIGHT = 23;  // X counts every link as 23, whatever its length
  var LINK = /https?:\/\/\S+/g;

  function xWeight(code) {
    return code <= 0x10FF || (code >= 0x2000 && code <= 0x200D) || (code >= 0x2010 && code <= 0x201F) || (code >= 0x2032 && code <= 0x2037) ? 1 : 2;
  }

  function length(platform, text) {
    var chars = Array.from(platform === 'x' ? text.replace(LINK, '') : text);
    if (platform !== 'x') return chars.length;
    var links = (text.match(LINK) || []).length;
    return chars.reduce(function (sum, c) { return sum + xWeight(c.codePointAt(0)); }, 0) + URL_WEIGHT * links;
  }

  function show(field) {
    var platform = field.getAttribute('data-count');
    var out = document.getElementById(field.getAttribute('data-count-out'));
    if (!out || !LIMITS[platform]) return;
    // Browsers hand a textarea's line breaks back as \n; the server stores them the same way.
    var n = length(platform, field.value.replace(/\r\n/g, '\n').trim());
    out.textContent = n + ' / ' + LIMITS[platform];
    out.classList.toggle('is-over', n > LIMITS[platform]);
  }

  document.addEventListener('input', function (event) {
    // poll.js will not reload a page that has typing in it.
    if (event.target.closest('form')) document.body.setAttribute('data-typed', '1');
    if (event.target.matches('[data-count]')) show(event.target);
  });
})();
