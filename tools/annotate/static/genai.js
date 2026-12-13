// The genai card: a reflection beside the chats.
(() => {
  // The line between the reflection and the chats can be dragged to give
  // either more room; double-click puts it back. Arrow keys move it when it
  // has focus. The width is remembered in this browser only.
  const KEY = 'genai-split';
  const read = () => { try { return parseFloat(localStorage.getItem(KEY)); } catch (e) { return NaN; } };
  const write = (value) => { try { value === null ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, value); } catch (e) { /* private window */ } };
  document.querySelectorAll('.sources--genai').forEach((grid) => {
    const columns = grid.querySelectorAll(':scope > .sourcecol');
    if (columns.length !== 2) return;
    const handle = document.createElement('div');
    handle.className = 'split-handle';
    handle.tabIndex = 0;
    handle.setAttribute('role', 'separator');
    handle.setAttribute('aria-orientation', 'vertical');
    handle.setAttribute('aria-label', 'Resize the reflection and the chats');
    handle.title = 'Drag to resize · double-click to reset';
    columns[0].after(handle);
    const set = (share, keep = true) => {
      share = Math.min(0.75, Math.max(0.2, share));
      grid.style.setProperty('--split', share);
      handle.setAttribute('aria-valuenow', Math.round(share * 100));
      if (keep) write(share);
    };
    const saved = read();
    if (saved > 0) set(saved, false);
    handle.addEventListener('pointerdown', (event) => {
      event.preventDefault();
      handle.setPointerCapture(event.pointerId);
      grid.classList.add('is-resizing');
      const move = (e) => { const box = grid.getBoundingClientRect(); set((e.clientX - box.left) / box.width); };
      const stop = () => {
        handle.removeEventListener('pointermove', move);
        grid.classList.remove('is-resizing');
      };
      handle.addEventListener('pointermove', move);
      handle.addEventListener('pointerup', stop, { once: true });
      handle.addEventListener('pointercancel', stop, { once: true });
    });
    handle.addEventListener('dblclick', () => { grid.style.removeProperty('--split'); write(null); });
    // The arrows move the line, not the card (deck.js listens on the document).
    handle.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      event.stopPropagation();
      const now = parseFloat(grid.style.getPropertyValue('--split')) || 0.4;
      set(now + (event.key === 'ArrowLeft' ? -0.05 : 0.05));
    });
  });

  // The bar under the split view sets its height: drag it, or the up and down
  // arrows when it has focus; double-click goes back to fitting the window.
  const HEIGHT = 'genai-height';
  document.querySelectorAll('.sources--genai').forEach((grid) => {
    const bar = document.createElement('div');
    bar.className = 'height-handle';
    bar.tabIndex = 0;
    bar.setAttribute('role', 'separator');
    bar.setAttribute('aria-orientation', 'horizontal');
    bar.setAttribute('aria-label', 'Resize the height of the reflection and the chats');
    bar.title = 'Drag to make taller or shorter · double-click to reset';
    grid.after(bar);
    const set = (px, keep = true) => {
      px = Math.max(320, Math.round(px));
      grid.style.height = px + 'px';
      if (keep) { try { localStorage.setItem(HEIGHT, px); } catch (e) { /* private window */ } }
    };
    let saved = NaN;
    try { saved = parseFloat(localStorage.getItem(HEIGHT)); } catch (e) { /* private window */ }
    if (saved > 0 && getComputedStyle(bar).display !== 'none') set(saved, false);
    bar.addEventListener('pointerdown', (event) => {
      event.preventDefault();
      bar.setPointerCapture(event.pointerId);
      grid.classList.add('is-resizing-height');
      const top = grid.getBoundingClientRect().top;
      const move = (e) => {
        set(e.clientY - top);
        // Dragging near the bottom of the window scrolls it, so the view can grow past it.
        if (e.clientY > innerHeight - 24) window.scrollBy(0, 12);
      };
      const stop = () => { bar.removeEventListener('pointermove', move); grid.classList.remove('is-resizing-height'); };
      bar.addEventListener('pointermove', move);
      bar.addEventListener('pointerup', stop, { once: true });
      bar.addEventListener('pointercancel', stop, { once: true });
    });
    bar.addEventListener('dblclick', () => { grid.style.removeProperty('height'); try { localStorage.removeItem(HEIGHT); } catch (e) { /* private window */ } });
    bar.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
      event.preventDefault();
      event.stopPropagation();
      set(grid.getBoundingClientRect().height + (event.key === 'ArrowUp' ? -60 : 60));
    });
  });

  // With only the student's turns shown, a run of replies is one line
  // ("ChatGPT · 11 replies"). Clicking it, or Enter or Space on it, opens
  // that run in place and closes it again.
  const runOf = (start) => {
    const run = [start];
    for (let next = start.nextElementSibling; next && next.classList.contains('turn--runs-on'); next = next.nextElementSibling) run.push(next);
    return run;
  };
  const toggle = (who) => {
    const start = who.closest('.turn');
    const open = !start.classList.contains('is-open');
    runOf(start).forEach((turn) => turn.classList.toggle('is-open', open));
    who.setAttribute('aria-expanded', String(open));
  };
  const studentOnly = (chat) => !!chat.querySelector('.chat__only input:checked');
  // Chats open showing only the student's turns; untick to see every reply.
  const boxes = document.querySelectorAll('.chat__only input');
  boxes.forEach((box) => box.addEventListener('change', () => {
    const chat = box.closest('.chat');
    chat.querySelectorAll('.turn--ai:not(.turn--runs-on) > .turn__who').forEach((who) => {
      if (box.checked) {
        who.tabIndex = 0;
        who.setAttribute('role', 'button');
        who.setAttribute('aria-expanded', String(who.closest('.turn').classList.contains('is-open')));
      } else {
        who.removeAttribute('tabindex');
        who.removeAttribute('role');
        who.removeAttribute('aria-expanded');
      }
    });
  }));
  boxes.forEach((box) => { box.checked = true; box.dispatchEvent(new Event('change')); });
  document.addEventListener('click', (event) => {
    const who = event.target.closest && event.target.closest('.turn--ai > .turn__who');
    if (who && studentOnly(who.closest('.chat'))) toggle(who);
  });
  // Enter here opens the run; it must not reach deck.js, where it would save the card.
  document.addEventListener('keydown', (event) => {
    const who = event.target.closest && event.target.closest('.turn--ai > .turn__who');
    if (!who || !studentOnly(who.closest('.chat')) || (event.key !== 'Enter' && event.key !== ' ')) return;
    event.preventDefault();
    event.stopPropagation();
    toggle(who);
  }, true);
  // The chats can be popped out into their own window, say on a second
  // screen, and put back. It is optional: by default they are in the card.
  // The card and the window talk over a BroadcastChannel: each card says
  // which card is open, and the window follows; closing the window, or Put
  // back, returns the chats to the card. The chats jot stays on the card.
  const popout = document.querySelector('[data-popout]');
  const where = location.pathname.match(/\/t\/(\d+)\/(?:triage|items)\/([^/?#]+)/);
  const trackId = popout ? popout.dataset.track : where && where[1];
  const channel = trackId && 'BroadcastChannel' in window ? new BroadcastChannel(`genai-chats-${trackId}`) : null;
  if (popout && channel) {
    let moving = false;
    channel.onmessage = ({ data }) => {
      if (data.type === 'card' && data.token !== popout.dataset.token) {
        moving = true;
        location.replace(popout.dataset.base + encodeURIComponent(data.token));
      } else if (data.type === 'card') {
        channel.postMessage({ type: 'here' });
      } else if (data.type === 'close') {
        window.close();
      }
    };
    channel.postMessage({ type: 'here' });
    popout.querySelector('[data-putback]').addEventListener('click', () => { channel.postMessage({ type: 'putback' }); window.close(); });
    window.addEventListener('pagehide', () => { if (!moving) channel.postMessage({ type: 'putback' }); });
  }
  const column = document.querySelector('.sourcecol--chats');
  // Every card says which card is open, chats or not, so an open window
  // never shows the chats of a card the coder has left.
  if (!popout && where && column && channel && !column.querySelector('.chats')) {
    channel.postMessage({ type: 'card', token: where[2] });
  }
  if (!popout && where && column && column.querySelector('.chats') && channel) {
    const grid = column.closest('.sources--genai');
    const url = location.pathname.replace(/\/(triage|items)\/[^/?#]+$/, `/chats/${where[2]}`);
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'quiet popout-button';
    button.textContent = 'Pop out ↗';
    button.title = 'Open the chats in their own window';
    column.querySelector('h2').append(button);
    const away = document.createElement('div');
    away.className = 'chats-away';
    away.innerHTML = '<p>The chats are open in their own window. Moving to another card takes them along.</p>'
      + '<button type="button" class="quiet">Bring them back</button>';
    column.querySelector('.chats').after(away);
    const popped = (on) => grid && grid.classList.toggle('chats-popped', on);
    button.addEventListener('click', () => {
      const win = window.open(url, 'genai-chats', 'popup,width=900,height=1000');
      // A blocked pop-up leaves the chats where they are, and says why.
      if (!win) { button.textContent = 'Pop-up blocked: allow pop-ups for this site'; return; }
      popped(true);
    });
    away.querySelector('button').addEventListener('click', () => { channel.postMessage({ type: 'close' }); popped(false); });
    channel.onmessage = ({ data }) => {
      if (data.type === 'here') popped(true);
      if (data.type === 'putback') popped(false);
    };
    channel.postMessage({ type: 'card', token: where[2] });
  }
})();
