// While the model is working on this kit, ask every few seconds whether it has
// finished, and show the result when it has. A page with typing in it is not
// reloaded under the person: they are told instead.
(function () {
  var note = document.querySelector('[data-poll]');
  if (!note) return;
  // The loading page counts the wait in seconds, from what the server said had passed.
  var clock = document.querySelector('[data-elapsed]');
  if (clock) {
    var from = Date.now() - 1000 * Number(clock.getAttribute('data-elapsed'));
    setInterval(function () {
      var s = Math.floor((Date.now() - from) / 1000);
      clock.textContent = Math.floor(s / 60) + ':' + ('0' + (s % 60)).slice(-2);
    }, 1000);
  }
  var stage = document.querySelector('[data-stage]');
  var timer = setInterval(function () {
    fetch(note.getAttribute('data-poll'), { credentials: 'same-origin', cache: 'no-store' })
      .then(function (response) { return response.ok ? response.json() : null; })
      .then(function (state) {
        if (state && stage) {
          (state.runs || []).forEach(function (run) {
            if (run.kind !== note.getAttribute('data-kind') || run.owner !== note.getAttribute('data-owner')) return;
            var n = Number(run.count).toLocaleString();
            stage.textContent = ({
              waiting: 'Waiting for one of this tool\u2019s two places in line.',
              pdf: 'Reading the text out of the PDF.',
              queued: 'Sent to ARC. Waiting for the model to start; other people\u2019s requests may be ahead.',
              thinking: 'ARC is thinking it through: ' + n + ' characters of reasoning so far.',
              writing: 'ARC is writing the answer: ' + n + ' characters so far.',
              again: 'Something came back over a platform\u2019s limit. ARC is writing it again.'
            })[run.stage] || 'Working.';
          });
        }
        if (state) {
          // The tree: a file whose run has ended trades its spinner for a tick.
          var live = (state.runs || []).map(function (run) { return run.kind + '|' + run.owner; });
          Array.prototype.forEach.call(document.querySelectorAll('.spin[data-run]'), function (spin) {
            if (live.indexOf(spin.getAttribute('data-run')) !== -1) return;
            var tick = document.createElement('span');
            tick.className = 'tree__done';
            tick.textContent = '\u2713';
            spin.parentNode.replaceChild(tick, spin);
          });
        }
        if (!state || state.working > 0) return;
        clearInterval(timer);
        if (document.body.hasAttribute('data-typed')) {
          (note.querySelector('[data-poll-note]') || note).textContent = 'The model has finished. Save what you have typed, then reload this page to see the result.';
        } else {
          // Without the last notice: it was about the request, not the result.
          var query = new URLSearchParams(location.search);
          query.delete('ok');
          query.delete('error');
          location.replace(location.pathname + (query.toString() ? '?' + query.toString() : ''));
        }
      })
      .catch(function () { /* the next tick tries again */ });
  }, stage ? 2000 : 4000);
})();
