// The share image: a picture drawn on a canvas from a design, in the lab
// site's colours and typefaces. Drawn here, in the browser, so the server needs
// no imaging library and the picture is the person's to save: "Download the
// image" hands the browser a PNG.
//
// A design is a plain object of words and choices (see repo.card_design for the
// same list on the server). The editor page keeps one in a hidden field and
// redraws on every change. The style panel's small preview has no design: it
// is drawn from the canvas's data attributes.
//
// The site's rules hold on the picture too: no gray text, amber is the strong
// amber on a light ground, and no box with a coloured left edge.
(function () {
  var SIZES = { wide: [1200, 675], linkedin: [1200, 627], square: [1080, 1080] };
  var COLORS = {
    light: { ground: '#FFFFFF', text: '#0F172A', line: '#CBD5E1', blue: '#2563EB', green: '#166534', amber: '#B45309' },
    dark: { ground: '#0F172A', text: '#F1F5F9', line: '#334155', blue: '#60A5FA', green: '#4ADE80', amber: '#FBBF24' }
  };
  var HEAD = '"Plus Jakarta Sans", ui-sans-serif, system-ui, sans-serif';
  var MONO = '"JetBrains Mono", ui-monospace, monospace';
  var EDGE = 72;
  var picture = null; // the person's own picture, if they chose one; never sent anywhere

  function wrap(ctx, text, width) {
    var lines = [], line = '';
    String(text).split(/\s+/).filter(Boolean).forEach(function (word) {
      var tried = line ? line + ' ' + word : word;
      if (line && ctx.measureText(tried).width > width) {
        lines.push(line);
        line = word;
      } else {
        line = tried;
      }
    });
    if (line) lines.push(line);
    return lines;
  }

  // The largest of the sizes at which the text fits in the lines allowed. At
  // the smallest it is cut, with an ellipsis, rather than run off the picture.
  function fit(ctx, text, weight, sizes, width, most) {
    var lines = [], size = sizes[sizes.length - 1];
    most = Math.max(1, most);
    for (var i = 0; i < sizes.length; i++) {
      size = sizes[i];
      ctx.font = weight + ' ' + size + 'px ' + HEAD;
      lines = wrap(ctx, text, width);
      if (lines.length <= most) return { size: size, lines: lines };
    }
    lines = lines.slice(0, most);
    var last = lines[most - 1] || '';
    while (last.length > 1 && ctx.measureText(last + '…').width > width) last = last.slice(0, -1);
    if (lines.length) lines[most - 1] = last.replace(/[\s,;:.]+$/, '') + '…';
    return { size: size, lines: lines };
  }

  function scaled(sizes, percent) {
    return sizes.map(function (size) { return Math.round(size * percent / 100); });
  }

  // The style panel's preview: a design made from the canvas's attributes.
  function fromAttributes(d) {
    var finding = d.layout === 'finding' && d.finding;
    return {
      size: 'wide', theme: d.theme, accent: d.accent, layout: finding ? 'finding' : 'title', align: 'left', band: 'top', ground: 'plain',
      scale: 100, dim: 55, rule: true, show_authors: true,
      kicker: d.lab || '', corner: d.venue || '', headline: finding ? d.finding : (d.title || ''), sub: finding ? (d.title || '') : '',
      authors: d.authors || '', footer: d.label || '', number: '', caption: ''
    };
  }

  function designOf(canvas) {
    if (canvas.dataset.design) {
      try { return JSON.parse(canvas.dataset.design); } catch (e) { /* fall through */ }
    }
    return fromAttributes(canvas.dataset);
  }

  // Contour lines, like the site's own background: a few slow waves in the accent.
  function contours(ctx, W, H, color) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.globalAlpha = 0.16;
    ctx.lineWidth = 2;
    for (var i = 0; i < 9; i++) {
      var y = H * (0.12 + i * 0.105);
      ctx.beginPath();
      ctx.moveTo(-20, y);
      for (var x = 0; x <= W + 40; x += 40) {
        ctx.lineTo(x, y + Math.sin(x / (150 + i * 14) + i * 1.3) * (16 + i * 2.5) + Math.sin(x / 61 + i) * 5);
      }
      ctx.stroke();
    }
    ctx.restore();
  }

  function cover(ctx, image, W, H) {
    var ratio = Math.max(W / image.width, H / image.height);
    var w = image.width * ratio, h = image.height * ratio;
    ctx.drawImage(image, (W - w) / 2, (H - h) / 2, w, h);
  }

  function draw(canvas) {
    var d = designOf(canvas);
    var size = SIZES[d.size] || SIZES.wide;
    var W = size[0], H = size[1];
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    var c = COLORS[d.theme] || COLORS.light;
    var accent = c[d.accent] || c.blue;
    var ctx = canvas.getContext('2d');
    var width = W - 2 * EDGE;
    var centred = d.align === 'center';
    var x = centred ? W / 2 : EDGE;
    var scale = Number(d.scale) || 100;
    var grow = H > 700 ? 1.2 : 1; // a square has more room: sizes grow with it
    ctx.textBaseline = 'top';

    ctx.fillStyle = c.ground;
    ctx.fillRect(0, 0, W, H);
    if (d.ground === 'picture' && picture) {
      cover(ctx, picture, W, H);
      // The ground's own colour laid over the picture, so the words keep their contrast.
      ctx.save();
      ctx.globalAlpha = Math.min(0.9, Math.max(0, (Number(d.dim) || 0) / 100));
      ctx.fillStyle = c.ground;
      ctx.fillRect(0, 0, W, H);
      ctx.restore();
    } else if (d.ground === 'contours') {
      contours(ctx, W, H, accent);
    }
    if (d.band === 'top') { ctx.fillStyle = accent; ctx.fillRect(0, 0, W, 14); }
    if (d.band === 'bottom') { ctx.fillStyle = accent; ctx.fillRect(0, H - 14, W, 14); }

    // Top row: the lab on the left, the venue on the right. Centred, one above the other.
    ctx.font = '600 22px ' + MONO;
    var top = 64;
    if (centred) {
      ctx.textAlign = 'center';
      ctx.fillStyle = accent;
      ctx.fillText(String(d.kicker || '').toUpperCase(), x, top);
      if (d.corner) { ctx.fillStyle = c.text; ctx.fillText(d.corner, x, top + 32); }
    } else {
      ctx.textAlign = 'left';
      ctx.fillStyle = accent;
      ctx.fillText(String(d.kicker || '').toUpperCase(), EDGE, top);
      if (d.corner) { ctx.fillStyle = c.text; ctx.textAlign = 'right'; ctx.fillText(d.corner, W - EDGE, top); }
    }
    ctx.textAlign = centred ? 'center' : 'left';

    function block(fitted, weight, color, y, leading) {
      ctx.font = weight + ' ' + fitted.size + 'px ' + HEAD;
      ctx.fillStyle = color;
      fitted.lines.forEach(function (line) {
        ctx.fillText(line, x, y);
        y += Math.round(fitted.size * leading);
      });
      return y;
    }

    var foot = H - 115; // where the rule sits
    var y = Math.round((centred && d.corner ? 170 : 150) * grow);
    if (d.layout === 'number' && d.number) {
      var big = Math.round(190 * grow * scale / 100);
      ctx.font = '800 ' + big + 'px ' + HEAD;
      ctx.fillStyle = accent;
      ctx.fillText(d.number, x, y - 10);
      y += big + 16;
      y = block(fit(ctx, d.caption || '', 700, scaled([44, 38, 34, 30], grow * 100), width, 3), 700, c.text, y, 1.2) + 18;
      if (d.sub && y < foot - 50) y = block(fit(ctx, d.sub, 600, [26], width, 1), 600, accent, y, 1.3) + 6;
    } else {
      var words = d.layout === 'number' ? (d.caption || d.headline || '') : (d.headline || '');
      var ladder = scaled(d.sub ? [54, 48, 42, 38, 34] : [66, 58, 52, 46, 40], scale * grow);
      // As many lines as the smallest size leaves room for, above the second line and the authors.
      var below = (d.sub ? 90 : 0) + (d.show_authors !== false && d.authors ? 50 : 0);
      var most = Math.floor((foot - y - below) / (ladder[ladder.length - 1] * 1.18));
      y = block(fit(ctx, words, 700, ladder, width, Math.min(7, most)), 700, c.text, y, 1.18) + 26;
      if (d.sub && y < foot - 50) y = block(fit(ctx, d.sub, 600, [28], width, 2), 600, accent, y, 1.3) + 8;
    }
    if (d.show_authors !== false && d.authors && y < foot - 40) {
      block(fit(ctx, d.authors, 500, d.sub || d.layout === 'number' ? [24] : [30, 26], width, y < foot - 80 ? 2 : 1), 500, c.text, y, 1.35);
    }

    // Bottom row: a rule, and what the post is about.
    if (d.rule !== false) { ctx.fillStyle = c.line; ctx.fillRect(EDGE, foot, width, 2); }
    if (d.footer) {
      ctx.fillStyle = accent;
      var label = fit(ctx, d.footer, 700, [30, 26, 22], width, 1);
      ctx.font = '700 ' + label.size + 'px ' + HEAD;
      ctx.fillText(label.lines[0] || '', x, foot + 28);
    }
    ctx.textAlign = 'left';
  }

  function drawAll() {
    Array.prototype.forEach.call(document.querySelectorAll('canvas[data-card]'), draw);
  }

  // The site's typefaces arrive after the page. Wait for them so the picture
  // is not drawn in a fallback; draw anyway if they never come.
  var wanted = document.fonts ? [document.fonts.load('700 60px ' + HEAD), document.fonts.load('600 22px ' + MONO)] : [];
  Promise.all(wanted).then(drawAll, drawAll);

  // The style panel: the preview follows the choices as they are made.
  var form = document.querySelector('[data-card-form]');
  if (form) {
    form.addEventListener('change', function (event) {
      var name = event.target.name || '';
      if (name.indexOf('card_') !== 0) return;
      Array.prototype.forEach.call(form.querySelectorAll('canvas[data-card]'), function (canvas) {
        canvas.dataset[name.slice(5)] = event.target.value;
        draw(canvas);
      });
    });
  }

  // The editor: every control with data-d is one field of the design.
  var editor = document.querySelector('[data-editor]');
  if (editor) {
    var canvas = editor.querySelector('canvas[data-card]');
    var out = editor.querySelector('[data-design-out]');
    var fills = JSON.parse(editor.getAttribute('data-fills') || '{}');
    var design = designOf(canvas);
    var controls = editor.querySelectorAll('[data-d]');

    var show = function (except) {
      Array.prototype.forEach.call(controls, function (control) {
        if (control === except) return; // not the one being typed in: the caret would jump
        var value = design[control.getAttribute('data-d')];
        if (control.type === 'checkbox') control.checked = value !== false;
        else control.value = value === undefined || value === null ? '' : value;
      });
      Array.prototype.forEach.call(editor.querySelectorAll('[data-out]'), function (o) { o.textContent = design[o.getAttribute('data-out')]; });
      Array.prototype.forEach.call(editor.querySelectorAll('[data-when]'), function (el) { el.hidden = design.ground !== el.getAttribute('data-when'); });
      Array.prototype.forEach.call(editor.querySelectorAll('[data-when-layout]'), function (el) { el.hidden = design.layout !== el.getAttribute('data-when-layout'); });
      Array.prototype.forEach.call(editor.querySelectorAll('[data-unless-layout]'), function (el) { el.hidden = design.layout === el.getAttribute('data-unless-layout'); });
    };
    var redraw = function () {
      var text = JSON.stringify(design);
      canvas.dataset.design = text;
      out.value = text;
      draw(canvas);
    };
    var changed = function (event) {
      var control = event.target.closest('[data-d]');
      if (!control) return;
      var name = control.getAttribute('data-d');
      design[name] = control.type === 'checkbox' ? control.checked : control.type === 'range' ? Number(control.value) : control.value;
      if (name === 'layout' && event.type === 'change' && fills[control.value]) {
        // A layout says different things: refill its words from the kit.
        Object.keys(fills[control.value]).forEach(function (key) { design[key] = fills[control.value][key]; });
      }
      show(control);
      redraw();
    };
    editor.addEventListener('input', changed);
    editor.addEventListener('change', changed);

    var chooser = editor.querySelector('[data-picture]');
    if (chooser) {
      chooser.addEventListener('change', function () {
        var file = chooser.files && chooser.files[0];
        if (!file) { picture = null; redraw(); return; }
        var image = new Image();
        var address = URL.createObjectURL(file);
        image.onload = function () { picture = image; URL.revokeObjectURL(address); redraw(); };
        image.onerror = function () { picture = null; URL.revokeObjectURL(address); redraw(); };
        image.src = address;
      });
    }
    show();
    redraw();
  }

  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-card-save]');
    if (!button) return;
    var canvas = document.getElementById(button.getAttribute('data-card-save'));
    if (!canvas) return;
    canvas.toBlob(function (blob) {
      if (!blob) return;
      var link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = button.getAttribute('data-name') || 'share-image.png';
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
    }, 'image/png');
  });
})();
