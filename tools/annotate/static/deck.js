// Keyboard play. Anything on the page with data-key="x" is clicked when x is
// pressed: a choice toggles, a button submits, a link opens. Typing in a text
// field is left alone; Escape leaves the field.
(function () {
  const typing = (el) =>
    el && (el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' ||
      (el.tagName === 'INPUT' && !['checkbox', 'radio'].includes(el.type)));

  // Put the "you are here" marker, and each teammate's dot, where their
  // share of the trail ends. Teammates standing together are spread sideways.
  const climbed = document.querySelector('.trail__gain');
  if (climbed) {
    const total = climbed.getTotalLength();
    const you = document.querySelector('.trail__you');
    if (you) {
      const at = climbed.getPointAtLength(total * Number(you.dataset.at));
      you.setAttribute('cx', at.x);
      you.setAttribute('cy', at.y);
      you.classList.remove('is-unplaced');
    }
    document.querySelectorAll('.mate').forEach((mate) => {
      const at = climbed.getPointAtLength(total * Number(mate.dataset.at));
      const x = at.x + Number(mate.dataset.shift) * 8;
      mate.querySelector('.mate__dot').setAttribute('cx', x);
      mate.querySelector('.mate__dot').setAttribute('cy', at.y);
      const name = mate.querySelector('.mate__name');
      name.setAttribute('x', x);
      name.setAttribute('y', at.y - 8);
      mate.classList.remove('is-unplaced');
    });
  }

  // A field that makes another one required once it has something in it:
  // a new code's name needs its definition.
  document.querySelectorAll('[data-needs]').forEach((el) => {
    const other = el.form && el.form.elements[el.dataset.needs];
    if (other) el.addEventListener('input', () => { other.required = el.value.trim() !== ''; });
  });

  // The meeting's codes, one line each. A definition shows on a ticked code,
  // on a row opened by its arrow, or on all of them: that choice is kept
  // from card to card.
  document.querySelectorAll('[data-defs]').forEach((box) => {
    const KEY = 'annotate-defs-all';
    const all = box.querySelector('[data-defs-all]');
    let showAll = false;
    try { showAll = localStorage.getItem(KEY) === '1'; } catch (e) { /* private window */ }
    const sync = () => {
      box.classList.toggle('is-all', showAll);
      if (all) all.textContent = showAll ? 'Hide definitions' : 'Show all definitions';
      box.querySelectorAll('.rows > li').forEach((li) => {
        const tick = li.querySelector('input[type="checkbox"]');
        li.querySelector('.row__more').setAttribute('aria-expanded', String(showAll || li.classList.contains('is-open') || tick.checked));
      });
    };
    box.classList.add('is-folding');
    box.addEventListener('change', sync);
    box.addEventListener('click', (event) => {
      const more = event.target.closest('.row__more');
      if (more) { more.closest('li').classList.toggle('is-open'); sync(); }
    });
    if (all) all.addEventListener('click', () => {
      showAll = !showAll;
      try { localStorage.setItem(KEY, showAll ? '1' : '0'); } catch (e) { /* private window */ }
      sync();
    });
    sync();
  });
  // Opening Add a code puts the cursor in its name.
  document.querySelectorAll('details.addcode').forEach((fold) => {
    fold.addEventListener('toggle', () => { if (fold.open) fold.querySelector('input').focus(); });
  });

  // A search box over a list: a row that does not mention every word typed is
  // hidden. Enter ticks the first row left, rather than sending the card.
  document.querySelectorAll('[data-filters]').forEach((box) => {
    const list = document.getElementById(box.dataset.filters);
    const rows = [...list.querySelectorAll('label')];
    const none = list.querySelector('p[hidden]');
    const shown = () => rows.filter((row) => !row.hidden);
    box.addEventListener('input', () => {
      const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
      rows.forEach((row) => {
        const text = row.textContent.toLowerCase();
        row.hidden = !words.every((word) => text.includes(word));
      });
      if (none) none.hidden = shown().length > 0;
    });
    box.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      const first = box.value.trim() && shown()[0];
      if (first) { first.control.click(); box.select(); }
    });
  });

  // The dashboard's box: a study card that does not mention every word typed
  // (its title or kind) is hidden. Enter opens the first card left. A series
  // card stays when its name or one of its studies matches, and opens to show
  // the rows that do.
  document.querySelectorAll('[data-find-cards]').forEach((box) => {
    const list = document.getElementById(box.dataset.findCards);
    const cards = [...list.querySelectorAll('[data-find]')];
    const none = list.querySelector('.find-none');
    const shown = () => cards.filter((card) => !card.hidden);
    box.addEventListener('input', () => {
      const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
      const matches = (text) => words.every((word) => text.includes(word));
      cards.forEach((card) => {
        const rows = [...card.querySelectorAll('[data-find-row]')];
        if (!rows.length) { card.hidden = !matches(card.dataset.find); return; }
        const all = matches(card.dataset.find);
        rows.forEach((row) => { row.hidden = !all && !matches(row.dataset.findRow); });
        card.hidden = rows.every((row) => row.hidden);
        if (words.length && !card.hidden) card.open = true;
      });
      none.hidden = shown().length > 0;
    });
    box.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      const first = shown()[0];
      if (first) (first.querySelector('[data-find-row]:not([hidden]) a') || first.querySelector('.track__title')).click();
    });
  });

  // The codes ticked on this card are listed under it. Every code has a line
  // there, shown only while its box is ticked; "Take off" unticks the box.
  const applied = document.querySelector('[data-applied]');
  if (applied) {
    const lines = [...applied.querySelectorAll('[data-code]')];
    const box = (line) => document.querySelector(`input[name="code"][value="${line.dataset.code}"]`);
    document.addEventListener('change', () => lines.forEach((line) => { line.hidden = !box(line).checked; }));
    applied.addEventListener('click', (event) => {
      const line = event.target.closest('button') && event.target.closest('[data-code]');
      if (line) box(line).click();
    });
  }

  // Quote: mark this card, or the passage selected in it, to find again.
  // Sent in the background, so a jot being written on the card stays as it
  // is. The text goes as plain text and comes back as plain text.
  const quoteForm = document.querySelector('[data-quote-form]');
  if (quoteForm) {
    // A click on the button must not clear the selection it is about to save.
    document.querySelector('[data-quote]')?.addEventListener('mousedown', (event) => event.preventDefault());
    quoteForm.addEventListener('submit', (event) => {
      event.preventDefault();
      event.stopPropagation();  // not a save of the card: unsaved typing stays unsaved
      const area = document.querySelector('[data-quote-area]');
      const picked = window.getSelection();
      let passage = '';
      if (area && picked && picked.rangeCount && !picked.isCollapsed && area.contains(picked.getRangeAt(0).commonAncestorContainer)) {
        passage = picked.toString().replace(/\s+/g, ' ').trim().slice(0, 1000);
      }
      quoteForm.elements.passage.value = passage;
      fetch(quoteForm.action, { method: 'POST', body: new FormData(quoteForm), headers: { Accept: 'application/json' }, credentials: 'same-origin' })
        .then((response) => (response.ok ? response.json() : Promise.reject(response)))
        .then((data) => {
          const button = document.querySelector('[data-quote]');
          button.classList.toggle('is-on', data.on);
          const flags = document.querySelector('[data-quote-flags]');
          if (flags) flags.toggleAttribute('hidden', !data.on);
          button.setAttribute('aria-pressed', String(data.on));
          button.querySelector('[data-quote-word]').textContent = data.on ? 'Quoted' : 'Quote';
          const mine = document.querySelector('[data-quote-mine]');
          const list = mine.querySelector('[data-quote-list]');
          list.replaceChildren(...data.quotes.map((text) => {
            const line = document.createElement('li');
            line.textContent = text || 'The whole card';
            return line;
          }));
          mine.hidden = !data.quotes.length;
          if (picked) picked.removeAllRanges();
          say(passage ? (data.quotes.includes(passage) ? 'Passage saved' : 'Passage taken off') : (data.on ? 'Card marked' : 'Marks taken off'), 2500, true);
        })
        .catch(() => say('That was not saved. Try again.', 4000));
    });
  }

  // Has anything on this card been changed and not saved? A box with no name
  // is not sent, so typing in it changes nothing.
  let dirty = false;
  let dirtyForm = null;  // the form the unsaved typing belongs to
  let dirtyBox = null;   // and the box it was typed in, where Stay puts the cursor back
  document.addEventListener('input', (event) => {
    if (event.target.form && event.target.name) { dirty = true; dirtyForm = event.target.form; dirtyBox = event.target; }
  });
  // A form with data-confirm asks before it is sent: for a step that cannot be
  // taken back, such as publishing a codebook version. data-confirm is what
  // the step does, data-confirm-title the question. Cancel is the default, and
  // Esc or a click on the dark backdrop cancels too. Without this script the
  // form is sent as it always was.
  let askDialog = null;
  document.addEventListener('submit', (event) => {
    const form = event.target;
    if (!form.dataset || !form.dataset.confirm || form.dataset.confirmed) return;
    event.preventDefault();
    event.stopPropagation();  // not sent yet: unsaved typing stays unsaved
    const button = event.submitter || form.querySelector('button:not([type="button"])');
    if (!askDialog) {
      askDialog = document.createElement('dialog');
      askDialog.className = 'leave';
      askDialog.setAttribute('aria-labelledby', 'ask-title');
      askDialog.innerHTML = '<h2 id="ask-title"></h2><p></p>'
        + '<div class="leave__actions">'
        + '<button type="button" class="quiet" data-act="cancel">Cancel</button>'
        + '<button type="button" class="leave__go" data-act="go"></button></div>';
      document.body.append(askDialog);
      askDialog.addEventListener('click', (click) => { if (click.target === askDialog) askDialog.close(); });
    }
    // The button's own words, without its key: "Publish codebook v1".
    const words = button ? [...button.childNodes].filter((n) => n.nodeName !== 'KBD').map((n) => n.textContent).join('').trim() : '';
    askDialog.querySelector('h2').textContent = form.dataset.confirmTitle || 'Are you sure?';
    askDialog.querySelector('p').textContent = form.dataset.confirm;
    askDialog.querySelector('[data-act="go"]').textContent = words || 'Continue';
    askDialog.querySelector('[data-act="cancel"]').onclick = () => askDialog.close();
    askDialog.querySelector('[data-act="go"]').onclick = () => {
      askDialog.close();
      form.dataset.confirmed = 'yes';
      if (button && button.isConnected) form.requestSubmit(button); else form.requestSubmit();
    };
    askDialog.onclose = () => { if (!form.dataset.confirmed && button && button.isConnected) button.focus({ preventScroll: true }); };
    askDialog.showModal();
    askDialog.querySelector('[data-act="cancel"]').focus();
  }, true);
  document.addEventListener('submit', () => { dirty = false; });

  // One message at a time, fixed at the foot of the page. Given `ms`, it is
  // fleeting: it goes after that long, or at the next thing typed. Without,
  // it stays until replaced.
  let noteTimer = 0;
  const say = (text, ms, ok) => {
    let note = document.querySelector('.leave-note');
    if (!note) {
      note = document.createElement('p');
      note.setAttribute('role', 'alert');
      document.body.append(note);
    }
    note.className = `flash ${ok ? 'flash--ok' : 'flash--error'} leave-note`;
    note.textContent = text;
    note.dataset.fleeting = ms ? 'yes' : '';
    clearTimeout(noteTimer);
    if (ms) noteTimer = setTimeout(() => note.remove(), ms);
  };
  document.addEventListener('input', () => {
    const note = document.querySelector('.leave-note[data-fleeting="yes"]');
    if (note) { clearTimeout(noteTimer); note.remove(); }
  });

  // Leaving a page with unsaved typing asks first, on every page of the bench:
  // a link (Back, Next, the trail, Esc) opens this dialog, and closing or
  // reloading the tab gets the browser's own warning. Stay is the default.
  let leaveDialog = null;
  const stay = () => {
    leaveDialog.close();
    if (dirtyBox && dirtyBox.isConnected) dirtyBox.focus({ preventScroll: true });
  };
  const askToLeave = (go) => {
    if (!leaveDialog) {
      leaveDialog = document.createElement('dialog');
      leaveDialog.className = 'leave';
      leaveDialog.setAttribute('aria-labelledby', 'leave-title');
      leaveDialog.innerHTML = '<h2 id="leave-title">Leave without saving?</h2>'
        + '<p>You have typed something here that is not saved yet.</p>'
        + '<div class="leave__actions">'
        + '<button type="button" class="quiet" data-act="stay">Stay</button>'
        + '<button type="button" class="leave__save" data-act="save"></button>'
        + '<button type="button" class="leave__go" data-act="leave">Leave without saving</button></div>';
      document.body.append(leaveDialog);
      // Stay, Esc and a click on the dark backdrop all close it and put the
      // cursor back in the box with the typing. Esc is handled here rather
      // than left to the browser, so the focus goes there and not to the link, and
      // it stops here: the page's own Esc link must not see it once this is shut.
      leaveDialog.addEventListener('click', (event) => { if (event.target === leaveDialog) stay(); });
      leaveDialog.addEventListener('keydown', (event) => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); stay(); } });
    }
    // form.elements, not querySelector: the button can be outside the form, tied to it by form="…".
    const save = dirtyForm && [...dirtyForm.elements].find((el) => el.dataset.key === 'Enter' && !el.disabled);
    const saveButton = leaveDialog.querySelector('[data-act="save"]');
    saveButton.hidden = !save;
    // The save button's own words, without its key: "Save and next", "Save jots".
    const words = save && [...(save.querySelector('b') || save).childNodes].filter((n) => n.nodeName !== 'KBD').map((n) => n.textContent).join('').trim();
    if (save) saveButton.textContent = words || 'Save';
    saveButton.onclick = () => { leaveDialog.close(); save.click(); };
    leaveDialog.querySelector('[data-act="stay"]').onclick = stay;
    leaveDialog.querySelector('[data-act="leave"]').onclick = () => { dirty = false; leaveDialog.close(); go(); };
    leaveDialog.showModal();
    leaveDialog.querySelector('[data-act="stay"]').focus();
  };
  document.addEventListener('click', (event) => {
    if (!dirty || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest && event.target.closest('a[href]');
    if (!link || link.target === '_blank' || link.hasAttribute('download') || link.closest('dialog')) return;
    const href = link.getAttribute('href');
    if (href.startsWith('#') || new URL(link.href, location.href).origin !== location.origin) return;
    event.preventDefault();
    askToLeave(() => { location.href = link.href; });
  }, true);
  window.addEventListener('beforeunload', (event) => {
    if (dirty) { event.preventDefault(); event.returnValue = ''; }
  });

  // Saving with a required jot left empty: the browser would only focus the
  // box, which can be off screen below a long chat, and seem to do nothing.
  // Bring the box into view, mark it, and say what is missing. Flag and
  // exclude buttons skip validation (formnovalidate), so they never get here.
  let checking = false;  // one save fires `invalid` on every empty box; only the first counts
  document.addEventListener('invalid', (event) => {
    const box = event.target;
    const jot = /^jot(_|$)/.test(box.name || '');
    if (checking) { if (jot) event.preventDefault(); return; }
    checking = true;
    setTimeout(() => { checking = false; });
    if (!jot) return;  // any other field keeps the browser's own message
    event.preventDefault();  // our message stands in for the browser's bubble
    const part = box.name === 'jot' ? 'card' : box.name.slice(4).replace(/_/g, ' ');
    const marked = [box, box.closest('label')].filter(Boolean);
    marked.forEach((el) => el.classList.add('is-missing'));
    box.addEventListener('input', () => marked.forEach((el) => el.classList.remove('is-missing')), { once: true });
    box.scrollIntoView({ behavior: 'smooth', block: 'center' });
    box.focus({ preventScroll: true });
    say(`Write a jot on the ${part} before saving, or flag the card with X.`, 6000);
  }, true);

  // A deck of slides: one shown big over a strip of them all. A click on the
  // strip, or the , and . buttons, changes which one is shown. `turn` is kept
  // on the element so the enlarged view can turn the slides as well.
  document.querySelectorAll('[data-pages]').forEach((deck) => {
    const main = deck.querySelector('.slides__main img');
    const count = Number(deck.dataset.count);
    const label = deck.querySelector('[data-page-count]');
    const thumbs = [...deck.querySelectorAll('[data-page]')];
    let at = 1;
    const show = (n) => {
      at = Math.min(count, Math.max(1, n));
      main.src = deck.dataset.src + at;
      main.alt = `Slide ${at} of ${count}`;
      if (label) label.textContent = `${at} / ${count}`;
      thumbs.forEach((thumb) => {
        if (Number(thumb.dataset.page) === at) thumb.setAttribute('aria-current', 'true');
        else thumb.removeAttribute('aria-current');
      });
      // Have the one after it ready, so turning the slides does not wait.
      if (at < count) new Image().src = deck.dataset.src + (at + 1);
      return main.src;
    };
    deck.turn = (by) => show(at + by);
    deck.addEventListener('click', (event) => {
      const thumb = event.target.closest('[data-page]');
      const step = event.target.closest('[data-page-step]');
      if (thumb) show(Number(thumb.dataset.page));
      else if (step) show(at + Number(step.dataset.pageStep));
    });
  });

  // The diagram, big. A click on it, or +, opens it over the page: scroll or
  // + and - to zoom toward the pointer, drag to move, 0 to fit, Esc to close.
  // While it is open no card key reaches the page behind it.
  const zoomers = document.querySelectorAll('[data-zoom]');
  if (zoomers.length) {
    const dialog = document.createElement('dialog');
    dialog.className = 'zoomed';
    dialog.setAttribute('aria-label', 'The diagram, enlarged');
    const stage = document.createElement('div');
    stage.className = 'zoomed__stage';
    const big = document.createElement('img');
    big.alt = 'Student diagram, enlarged';
    big.draggable = false;
    stage.append(big);
    const bar = document.createElement('p');
    bar.className = 'zoomed__bar';
    const hint = document.createElement('span');
    hint.className = 'hint';
    hint.textContent = 'Scroll or + and - to zoom, drag to move, 0 to fit.';
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'quiet';
    close.innerHTML = 'Close <kbd>Esc</kbd>';
    bar.append(hint, close);
    dialog.append(stage, bar);
    document.body.append(dialog);

    let scale = 1, x = 0, y = 0;
    const apply = () => { big.style.transform = `translate(${x}px, ${y}px) scale(${scale})`; };
    const fit = () => { scale = 1; x = 0; y = 0; apply(); };
    // Zoom by a factor, keeping the point under (px, py) where it is.
    const zoomAt = (factor, px, py) => {
      const next = Math.min(8, Math.max(1, scale * factor));
      const rect = stage.getBoundingClientRect();
      const cx = (px ?? rect.left + rect.width / 2) - rect.left - rect.width / 2;
      const cy = (py ?? rect.top + rect.height / 2) - rect.top - rect.height / 2;
      x = cx - (cx - x) * (next / scale);
      y = cy - (cy - y) * (next / scale);
      scale = next;
      if (scale === 1) { x = 0; y = 0; }
      apply();
    };

    let slides = null;  // the deck of slides the open picture is from, if it is from one
    zoomers.forEach((button) => button.addEventListener('click', () => {
      const img = button.querySelector('img');
      big.src = img.currentSrc || img.src;
      slides = button.closest('[data-pages]');
      hint.textContent = (slides ? ', and . to turn the slides. ' : '') + 'Scroll or + and - to zoom, drag to move, 0 to fit.';
      fit();
      dialog.showModal();
      close.focus();
    }));
    close.addEventListener('click', () => dialog.close());
    // A click on the dark backdrop closes it too.
    dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
    stage.addEventListener('wheel', (event) => {
      event.preventDefault();
      zoomAt(Math.exp(-event.deltaY * 0.0015), event.clientX, event.clientY);
    }, { passive: false });
    stage.addEventListener('dblclick', (event) => {
      if (scale > 1) fit(); else zoomAt(2.5, event.clientX, event.clientY);
    });
    let drag = null;
    stage.addEventListener('pointerdown', (event) => {
      drag = { px: event.clientX, py: event.clientY, x, y };
      stage.setPointerCapture(event.pointerId);
      stage.classList.add('is-dragging');
    });
    stage.addEventListener('pointermove', (event) => {
      if (!drag) return;
      x = drag.x + event.clientX - drag.px;
      y = drag.y + event.clientY - drag.py;
      apply();
    });
    const drop = () => { drag = null; stage.classList.remove('is-dragging'); };
    stage.addEventListener('pointerup', drop);
    stage.addEventListener('pointercancel', drop);
    dialog.addEventListener('keydown', (event) => {
      if (event.key === '+' || event.key === '=') zoomAt(1.4);
      else if (event.key === '-' || event.key === '_') zoomAt(1 / 1.4);
      else if (event.key === '0') fit();
      else if (slides && (event.key === ',' || event.key === '.')) { big.src = slides.turn(event.key === ',' ? -1 : 1); fit(); }
      else return;
      event.preventDefault();
    });
  }

  document.addEventListener('keydown', (event) => {
    // The enlarged diagram has its own keys; nothing goes to the card behind it.
    // A dialog that is open (the enlarged picture, Leave without saving) has its own keys.
    if (document.querySelector('dialog[open]')) return;
    const active = document.activeElement;
    // Ctrl+Enter from a text box is the card's main button.
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && typing(active) && active.form) {
      const main = active.form.querySelector('[data-key="Enter"]:not([disabled])');
      if (main) { event.preventDefault(); main.click(); }
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (typing(active)) {
      if (event.key === 'Escape') active.blur();
      return;
    }
    // Leave the browser's own behaviour for a focused button, link or radio group.
    if (event.key === 'Enter' && active && ['BUTTON', 'A', 'SUMMARY'].includes(active.tagName)) return;
    if (event.key.startsWith('Arrow') && active && active.type === 'radio') return;

    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    const target = document.querySelector(`[data-key="${CSS.escape(key)}"]:not([disabled])`);
    if (!target || target.offsetParent === null) return;  // not on screen, e.g. inside a closed panel
    event.preventDefault();
    // A key on a label puts the cursor in its box.
    if (target.tagName === 'LABEL' && target.control) { target.control.focus(); return; }
    // A key on a link is a click, so unsaved typing gets the same dialog.
    target.click();
  });
})();
