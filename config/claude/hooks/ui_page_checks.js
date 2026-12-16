// Runs in the page for ui_page_checks.py. Returns the findings it can measure
isLocal => {
  const found = [];
  let unmeasured = 0;
  // Code points, so that cutting never leaves half of an emoji
  const short = text => Array.from(text.replace(/\s+/g, ' ')).slice(0, 40).join('');
  const add = (rule, message, el) => {
    const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '')
      + [...el.classList].slice(0, 2).map(c => '.' + c).join('');
    // Its own text tells an element from others with the same tag and classes.
    // Children's text would rename a container whenever its content changed
    const own = [...el.childNodes].filter(n => n.nodeType === 3)
      .map(n => n.textContent).join(' ').trim();
    found.push([rule, message, name, el === document.body ? '' : short(own)]);
  };
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const pen = canvas.getContext('2d', {willReadFrequently: true});
  const rgba = color => {
    pen.clearRect(0, 0, 1, 1);
    pen.fillStyle = color;
    pen.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = pen.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const over = (top, under) => [0, 1, 2]
    .map(i => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
  const scheme = getComputedStyle(document.documentElement).colorScheme;
  const paper = scheme.includes('dark') && !scheme.includes('light')
    ? [18, 18, 18, 1] : [255, 255, 255, 1];
  const background = el => {
    const layers = [];
    for (let node = el; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.backgroundImage !== 'none') return null;
      const color = rgba(style.backgroundColor);
      if (color[3]) layers.push(color);
      if (color[3] === 1) break;
    }
    return layers.reverse().reduce((under, top) => over(top, under), paper);
  };
  const luminance = color => {
    const [r, g, b] = color.slice(0, 3).map(v => {
      const c = v / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const isBoxed = style => style.boxShadow !== 'none'
    || (parseFloat(style.borderTopWidth) > 0 && parseFloat(style.borderLeftWidth) > 0);
  const isCard = el => {
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    return isBoxed(style) && parseFloat(style.borderTopLeftRadius) > 0
      && box.width > 120 && box.height > 64
      && !el.matches('input, textarea, select, button, a, dialog, table');
  };

  const width = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth > width + 1)
    add('page-overflow', 'the page scrolls sideways', document.body);
  const margin = width <= 480 ? 12 : 16;

  for (const el of document.body.querySelectorAll('*')) {
    if (el.closest('svg, script, style, noscript, [aria-hidden="true"]')) continue;
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    // A local file has no network, so its remote images cannot load here
    if (el.tagName === 'IMG' && el.complete && !el.naturalWidth
        && !(isLocal && /^https?:/.test(el.src)))
      add('broken-image', 'image did not load', el);
    if (style.opacity === '0' && el.textContent.trim().length >= 80
        && !el.closest('[role="tooltip"], [role="menu"], dialog, [popover]'))
      add('hidden-content', 'text stays invisible after load, check its reveal', el);
    if (!el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})
        || !box.width || !box.height) continue;
    if (el.matches('button, a[href], input:not([type=hidden]), select, [role=button]')) {
      const inline = style.display === 'inline' && el.tagName === 'A';
      // A label enlarges a checkbox's target. A 1px box is for screen readers
      const exempt = inline || box.width <= 1 || box.height <= 1
        || (el.matches('[type=checkbox], [type=radio]') && el.labels.length);
      if (!exempt && (box.width < 24 || box.height < 24))
        add('small-target', 'target under 24px', el);
      const label = el.innerText?.trim() || el.getAttribute('aria-label')
        || el.getAttribute('aria-labelledby') || el.title || el.value
        || el.labels?.length || el.alt || el.matches('input[type=submit], input[type=reset]')
        || el.querySelector('img[alt]:not([alt=""]), [aria-label], svg title');
      if (!label) add('unnamed-control', 'control has no accessible name', el);
    }
    if (isCard(el)) {
      for (let up = el.parentElement; up && up !== document.body; up = up.parentElement)
        if (isCard(up)) { add('nested-cards', 'card inside a card', el); break; }
    }
    const texts = [...el.childNodes]
      .filter(n => n.nodeType === 3 && n.textContent.trim());
    if (!texts.length) continue;
    const length = texts.map(n => n.textContent.trim()).join(' ').length;
    const size = parseFloat(style.fontSize);
    if (size < 12) add('tiny-text', 'text under 12px', el);
    const range = document.createRange();
    range.selectNodeContents(el);
    const rows = [...range.getClientRects()];
    const lines = new Set(rows.map(r => Math.round(r.top))).size;
    const leading = parseFloat(style.lineHeight) / size;
    if (lines >= 3 && size <= 20 && leading < 1.3)
      add('tight-leading', 'line height under 1.3 in running text', el);
    if (lines >= 3 && length / lines > 90)
      add('long-lines', 'lines over 90 characters', el);
    if (length >= 40 && !el.closest('pre, table')) {
      const left = Math.min(...rows.map(r => r.left));
      const right = Math.max(...rows.map(r => r.right));
      if (left >= 0 && right <= width + 1
          && (left < margin || right > width - margin))
        add('edge-text', `text under ${margin}px from the screen edge`, el);
    }
    if (style.overflowX === 'hidden' && style.textOverflow !== 'ellipsis'
        && el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 4)
      add('clipped-text', 'text is cut off', el);
    const fill = rgba(style.backgroundColor);
    // Inline highlights such as <mark> hug their text on purpose
    if ((fill[3] || isBoxed(style)) && el !== document.body && rows.length
        && style.display !== 'inline') {
      const inset = Math.min(...rows.map(r => r.left - box.left));
      if (inset >= 0 && inset < 4)
        add('cramped-padding', 'text touches the edge of its box', el);
    }
    const under = background(el);
    if (!under || style.webkitBackgroundClip === 'text') { unmeasured++; continue; }
    const front = luminance(over(rgba(style.color), under));
    const back = luminance(under);
    const ratio = (Math.max(front, back) + 0.05) / (Math.min(front, back) + 0.05);
    const needed = size >= 24 || (size >= 18.66 && style.fontWeight >= 700) ? 3 : 4.5;
    if (ratio < needed && !el.closest(':disabled, [aria-disabled="true"]'))
      add('low-contrast', `contrast ${ratio.toFixed(2)}:1, needs ${needed}:1`, el);
  }

  let level = 0;
  for (const heading of document.querySelectorAll('h1, h2, h3, h4, h5, h6')) {
    const next = Number(heading.tagName[1]);
    if (level && next > level + 1)
      add('skipped-heading', `h${level} is followed by h${next}`, heading);
    level = next;
  }
  return {found, unmeasured};
}
