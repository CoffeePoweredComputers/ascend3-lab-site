// Copy buttons. Nothing in this tool posts anywhere: a person copies each
// post and pastes it themselves. A button names the field it copies with
// data-copy="<id>".
(function () {
  function say(button) {
    var was = button.textContent;
    button.textContent = 'Copied';
    setTimeout(function () { button.textContent = was; }, 1500);
  }

  function byHand(text, button) {
    // Older browsers, and pages not served over https on a developer's machine.
    var box = document.createElement('textarea');
    box.value = text;
    box.setAttribute('readonly', '');
    box.className = 'sr';
    document.body.appendChild(box);
    box.select();
    try { if (document.execCommand('copy')) say(button); } catch (e) { /* nothing more to try */ }
    box.remove();
  }

  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-copy]');
    if (!button) return;
    var field = document.getElementById(button.getAttribute('data-copy'));
    if (!field) return;
    var text = 'value' in field ? field.value : field.textContent;
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { say(button); }, function () { byHand(text, button); });
    } else {
      byHand(text, button);
    }
  });
})();
