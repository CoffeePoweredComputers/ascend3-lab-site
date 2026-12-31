// The share image: a 1200 x 675 picture drawn on a canvas from the element's
// data attributes, in the lab site's colours and typefaces. Drawn here, in the
// browser, so the server needs no imaging library and the picture is the
// person's to save: "Download the image" hands the browser a PNG.
//
// The site's rules hold on the picture too: no gray text, amber is the strong
// amber on a light ground, and no box with a coloured left edge.
(function () {
  var W = 1200, H = 675, EDGE = 72;
  var COLORS = {
    light: { ground: '#FFFFFF', text: '#0F172A', line: '#CBD5E1', blue: '#2563EB', green: '#166534', amber: '#B45309' },
    dark: { ground: '#0F172A', text: '#F1F5F9', line: '#334155', blue: '#60A5FA', green: '#4ADE80', amber: '#FBBF24' }
  };
  var HEAD = '"Plus Jakarta Sans", ui-sans-serif, system-ui, sans-serif';
  var MONO = '"JetBrains Mono", ui-monospace, monospace';

  function wrap(ctx, text, width) {
    var lines = [], line = '';
    text.split(/\s+/).filter(Boolean).forEach(function (word) {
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
    for (var i = 0; i < sizes.length; i++) {
      size = sizes[i];
      ctx.font = weight + ' ' + size + 'px ' + HEAD;
      lines = wrap(ctx, text, width);
      if (lines.length <= most) return { size: size, lines: lines };
    }
    lines = lines.slice(0, most);
    var last = lines[most - 1];
    while (last.length > 1 && ctx.measureText(last + '…').width > width) last = last.slice(0, -1);
    lines[most - 1] = last.replace(/[\s,;:.]+$/, '') + '…';
    return { size: size, lines: lines };
  }

  function block(ctx, fitted, weight, color, y, leading) {
    ctx.font = weight + ' ' + fitted.size + 'px ' + HEAD;
    ctx.fillStyle = color;
    fitted.lines.forEach(function (line) {
      ctx.fillText(line, EDGE, y);
      y += Math.round(fitted.size * leading);
    });
    return y;
  }

  function draw(canvas) {
    var d = canvas.dataset;
    var c = COLORS[d.theme] || COLORS.light;
    var accent = c[d.accent] || c.blue;
    var ctx = canvas.getContext('2d');
    var width = W - 2 * EDGE;
    ctx.textBaseline = 'top';
    ctx.textAlign = 'left';

    ctx.fillStyle = c.ground;
    ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = accent;
    ctx.fillRect(0, 0, W, 14);

    // Top row: the lab on the left, the venue on the right.
    ctx.font = '600 22px ' + MONO;
    ctx.fillStyle = accent;
    ctx.fillText((d.lab || '').toUpperCase(), EDGE, 64);
    if (d.venue) {
      ctx.fillStyle = c.text;
      ctx.textAlign = 'right';
      ctx.fillText(d.venue, W - EDGE, 64);
      ctx.textAlign = 'left';
    }

    var y = 150;
    if (d.layout === 'finding' && d.finding) {
      y = block(ctx, fit(ctx, d.finding, 700, [54, 48, 42, 38, 34], width, 5), 700, c.text, y, 1.2) + 26;
      y = block(ctx, fit(ctx, d.title || '', 600, [28], width, 2), 600, accent, y, 1.3) + 8;
      if (d.authors) block(ctx, fit(ctx, d.authors, 500, [24], width, 1), 500, c.text, y, 1.3);
    } else {
      y = block(ctx, fit(ctx, d.title || '', 700, [66, 58, 52, 46, 40], width, 4), 700, c.text, y, 1.16) + 28;
      if (d.authors) block(ctx, fit(ctx, d.authors, 500, [30, 26], width, 2), 500, c.text, y, 1.35);
    }

    // Bottom row: a rule, and what the post is about.
    ctx.fillStyle = c.line;
    ctx.fillRect(EDGE, 560, width, 2);
    ctx.fillStyle = accent;
    var label = fit(ctx, d.label || '', 700, [30, 26, 22], width, 1);
    ctx.font = '700 ' + label.size + 'px ' + HEAD;
    ctx.fillText(label.lines[0] || '', EDGE, 588);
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
