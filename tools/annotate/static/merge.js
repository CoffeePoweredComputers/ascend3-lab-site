// The merge's sorting table. A personal code is moved by dragging its chip
// onto a pile; the server does the move (the same /merge/move a form would
// post) and sends the page back, and only the board is swapped in, so the
// meeting keeps its place on the screen. Clicking a chip or a pile's name
// opens it in the side panel.
(function () {
  const board = document.getElementById('mboard');
  if (!board) return;
  const base = board.dataset.base;
  const flash = document.getElementById('mflash');
  const undo = [];      // {id, from, agreed}: moves made on this screen, newest last
  let open = null;      // what the side panel shows: 'c12', 'm3' or nothing
  let dragged = null;   // the chip being dragged
  let busy = false;

  const esc = (v) => (window.CSS && CSS.escape ? CSS.escape(v) : v);
  const chipOf = (id) => board.querySelector('.mchip[data-code="' + esc(id) + '"]');
  const piles = () => board.querySelectorAll('.mpile[data-zone]');
  const plural = (n) => n + ' card' + (n === 1 ? '' : 's');

  // Light the piles holding codes that share cards with this chip, and say
  // how many. The line it writes in always has its height, so nothing moves.
  function light(chip) {
    const near = chip ? JSON.parse(chip.dataset.near || '{}') : {};
    piles().forEach((pile) => {
      const line = pile.querySelector('.mnear');
      if (!line) return;
      let n = 0;
      if (chip && !pile.contains(chip)) pile.querySelectorAll('.mchip').forEach((c) => { n += near[c.dataset.code] || 0; });
      pile.classList.toggle('is-near', n > 0);
      line.textContent = n ? plural(n) + ' shared with this code' : '';
    });
  }

  function show(id) {
    const panel = id && board.querySelector('[data-panel="' + esc(id) + '"]');
    open = panel ? id : null;
    board.querySelectorAll('[data-panel]').forEach((p) => { p.hidden = p !== (panel || board.querySelector('[data-panel="help"]')); });
    board.querySelectorAll('.mchip').forEach((c) => c.classList.toggle('is-open', open === 'c' + c.dataset.code));
    piles().forEach((p) => p.classList.toggle('is-open', open === 'm' + p.dataset.zone));
    light(open && open[0] === 'c' ? chipOf(open.slice(1)) : null);
    const button = board.querySelector('[data-undo]');
    if (button) button.disabled = !undo.length;
  }

  // Post, then put the board the server sends back in place of this one.
  // True when the server took it.
  async function send(path, fields) {
    busy = true;
    board.classList.add('is-busy');
    try {
      const response = await fetch(base + path, { method: 'POST', body: new URLSearchParams(fields) });
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const next = page.getElementById('mboard');
      if (!next) { location.href = response.url; return false; }   // signed out, or the stage closed
      board.replaceChildren(...Array.from(next.childNodes).map((n) => document.importNode(n, true)));
      const error = page.querySelector('.flash--error:not(#mflash)');
      flash.textContent = error ? error.textContent : '';
      flash.hidden = !error;
      return !error;
    } catch (e) {
      flash.textContent = 'That did not reach the server. Check the connection and try again.';
      flash.hidden = false;
      return false;
    } finally {
      busy = false;
      board.classList.remove('is-busy');
    }
  }

  async function move(id, to) {
    const chip = chipOf(id);
    const from = chip.closest('[data-zone]').dataset.zone;
    if (from === to) return;
    const agreed = Array.from(board.querySelectorAll('.mpile.is-agreed')).map((p) => p.dataset.zone);
    if (await send('/move', { pcode: id, to: to })) undo.push({ id: id, from: from, agreed: agreed });
    const pile = chipOf(id) && chipOf(id).closest('.mpile[id]');
    show(pile ? pile.id : 'c' + id);
  }

  async function undoLast() {
    const last = undo.pop();
    if (!last) return;
    await send('/move', { pcode: last.id, to: last.from });
    // The move cleared the mark on the two piles it touched: put those back.
    for (const zone of last.agreed) {
      const pile = board.querySelector('.mpile[data-zone="' + esc(zone) + '"]');
      if (pile && !pile.classList.contains('is-agreed')) await send('/agree', { mcode: zone, on: '1' });
    }
    show('c' + last.id);
  }

  board.addEventListener('click', (e) => {
    if (busy) return;
    if (e.target.closest('[data-undo]')) { undoLast(); return; }
    const name = e.target.closest('[data-open]');
    if (name) { show(open === name.dataset.open ? null : name.dataset.open); return; }
    const chip = e.target.closest('.mchip');
    if (chip) show(open === 'c' + chip.dataset.code ? null : 'c' + chip.dataset.code);
  });
  board.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.matches('.mchip')) { e.preventDefault(); e.target.click(); }
    if (e.key === 'Escape' && !e.target.matches('input, textarea')) show(null);
  });
  // Agree, and a pile's name and definition, are ordinary forms: sent the same way.
  board.addEventListener('submit', (e) => {
    const form = e.target.closest('form[data-live]');
    if (!form) return;
    e.preventDefault();
    if (busy) return;
    const fields = {};
    new FormData(form).forEach((v, k) => { fields[k] = v; });
    send(form.getAttribute('action').slice(base.length), fields).then(() => show(open));
  });

  // Dragging. Nothing is redrawn while a drag is under way, so targets hold still.
  const target = (e) => {
    const zone = e.target.closest('[data-zone]');
    if (!zone || !dragged) return null;
    // A code about one part cannot go into a pile about another.
    return zone.dataset.part && zone.dataset.part !== dragged.dataset.part ? null : zone;
  };
  board.addEventListener('dragstart', (e) => {
    const chip = e.target.closest('.mchip');
    if (!chip || busy) { e.preventDefault(); return; }
    dragged = chip;
    e.dataTransfer.setData('text/plain', chip.dataset.code);
    e.dataTransfer.effectAllowed = 'move';
    board.classList.add('is-dragging');
    piles().forEach((p) => p.classList.toggle('is-no', !!p.dataset.part && p.dataset.part !== chip.dataset.part));
    light(chip);
  });
  board.addEventListener('dragover', (e) => {
    const zone = target(e);
    if (!zone) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    zone.classList.add('is-over');
  });
  board.addEventListener('dragleave', (e) => {
    const zone = e.target.closest('[data-zone]');
    if (zone && !zone.contains(e.relatedTarget)) zone.classList.remove('is-over');
  });
  board.addEventListener('drop', (e) => {
    const zone = target(e);
    if (!zone) return;
    e.preventDefault();
    const id = dragged.dataset.code;
    dragged = null;
    move(id, zone.dataset.zone);
  });
  board.addEventListener('dragend', () => {
    dragged = null;
    board.classList.remove('is-dragging');
    board.querySelectorAll('.is-over, .is-no').forEach((z) => z.classList.remove('is-over', 'is-no'));
    if (!busy) show(open);
  });

  show(location.hash.length > 1 ? location.hash.slice(1) : null);
})();
