// Runs in the page for ui_page_checks.py. Returns the findings it can measure
isLocal => {
  const found = [];
  let unmeasured = 0;
  // Scrolling to each text can force layout on every step of a large page
  const HIT_TEST_BUDGET_MS = 3000;
  const started = performance.now();
  let untested = 0;
  // Code points, so that cutting never leaves half of an emoji
  const short = text => Array.from(text.replace(/\s+/g, ' ')).slice(0, 40).join('');
  // Numbers elements, so one seen at two viewports counts once
  const order = new Map([...document.querySelectorAll('*')].map((el, i) => [el, i]));
  const add = (rule, message, el) => {
    const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '')
      + [...el.classList].slice(0, 2).map(c => '.' + c).join('');
    // Its own text tells an element from others with the same tag and classes.
    // Children's text would rename a container whenever its content changed
    const own = [...el.childNodes].filter(n => n.nodeType === 3)
      .map(n => n.textContent).join(' ').trim();
    const text = el === document.body ? '' : short(own);
    found.push([rule, message, name, text, order.get(el)]);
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
  // How colorful a color looks, from 0 to 1. HSL saturation will not do: it calls
  // an off-white page saturated
  const chroma = ([r, g, b]) => (Math.max(r, g, b) - Math.min(r, g, b)) / 255;
  const isShouting = (style, text) => style.textTransform === 'uppercase'
    || (/\p{Lu}/u.test(text) && !/\p{Ll}/u.test(text));
  const animatesForever = style => style.animationName !== 'none'
    && style.animationIterationCount.split(', ').includes('infinite');
  const movesSideways = k =>
    /translate(X|3d)?\(\s*(?!0(px|%)?\s*[,)])/.test(k.transform || '')
      || Boolean(k.translate && !/^(none|0(px|%)?(\s|$))/.test(k.translate));
  // The element below the point, after bringing the text on screen. Every scroll
  // position it changed is put back, so later measurements see the page as it was
  const covering = (el, range) => {
    const scrolled = [];
    for (let node = el; node; node = node.parentElement)
      scrolled.push([node, node.scrollLeft, node.scrollTop]);
    el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
    const spot = range.getClientRects()[0];
    const hit = spot && document.elementFromPoint(
      spot.left + spot.width / 2, spot.top + spot.height / 2);
    for (const [node, left, top] of scrolled)
      node.scrollTo({left, top, behavior: 'instant'});
    return hit;
  };
  const isShown = el => el.checkVisibility({checkOpacity: true,
    checkVisibilityCSS: true}) && el.getBoundingClientRect().height > 0;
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
        && !(isLocal && /^(https?:|file:\/\/[^/])/.test(el.src)))
      add('broken-image', 'image did not load', el);
    if (style.opacity === '0' && el.textContent.trim().length >= 80
        && !el.closest('[role="tooltip"], [role="menu"], dialog, [popover]'))
      add('hidden-content', 'text stays invisible after load, check its reveal', el);
    if (!el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})
        || !box.width || !box.height) {
      continue;
    }
    if (el.tagName === 'IMG' && style.opacity > 0 && style.opacity < 0.15)
      add('buried-image', 'image too faint to be seen', el);
    if (animatesForever(style)) {
      if (box.width <= 16 && box.height <= 16
          && parseFloat(style.borderTopLeftRadius) >= box.width / 2 - 1)
        add('pulsing-dot', 'pulsing dot, keep only for live data', el);
      else if (box.width <= 4 && box.height >= 12)
        add('blinking-cursor', 'blinking cursor where nothing is typed', el);
      else if (box.width > width * 0.4 && el.getAnimations().some(a =>
          a.effect.getKeyframes().some(movesSideways)))
        add('marquee', 'content scrolls by itself', el);
    }
    if (el.tagName === 'MARQUEE') add('marquee', 'content scrolls by itself', el);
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
    // Highlights hug their text on purpose, rounded inline badges do not
    const highlight = style.display === 'inline'
      && (el.matches('mark, code, kbd') || !parseFloat(style.borderTopLeftRadius));
    if ((fill[3] || isBoxed(style)) && el !== document.body && rows.length
        && !highlight) {
      const inset = Math.min(...rows.map(r => r.left - box.left));
      if (inset >= 0 && inset < 4)
        add('cramped-padding', 'text touches the edge of its box', el);
    }
    const wording = texts.map(n => n.textContent.trim()).join(' ');
    if (length >= 80 && isShouting(style, wording) && !el.closest('pre, code'))
      add('all-caps-body', 'a long passage in capitals', el);
    if (el.tagName === 'H1' && size >= 48 && el.textContent.trim().length >= 60)
      add('oversized-h1', 'a whole sentence at display size', el);
    const family = style.fontFamily.toLowerCase();
    const serif = /(?<!sans-)serif|fraunces|playfair|recoleta|newsreader/;
    if (size >= 40 && style.fontStyle === 'italic' && serif.test(family))
      add('italic-serif-display', 'oversized italic serif headline', el);
    // A 1px box is text for screen readers, which nothing can cover
    if (box.width > 1 && box.height > 1) {
      if (performance.now() - started > HIT_TEST_BUDGET_MS) untested++;
      else {
        const hit = covering(el, range);
        let floating = false;
        for (let node = hit; node; node = node.parentElement)
          floating ||= ['fixed', 'sticky'].includes(getComputedStyle(node).position);
        if (hit && !floating && !el.contains(hit) && !hit.contains(el)
            && hit.checkVisibility({checkOpacity: true})
            && rgba(getComputedStyle(hit).backgroundColor)[3] === 1)
          add('text-occlusion', 'text is covered by another element', el);
      }
    }
    if (style.position === 'absolute') {
      // Only containers from the containing block upwards can clip it
      let frame = el.offsetParent;
      while (frame && getComputedStyle(frame).overflow === 'visible')
        frame = frame.parentElement;
      if (frame && frame !== document.body && frame !== document.documentElement
          && getComputedStyle(frame).overflow === 'hidden') {
        const edge = frame.getBoundingClientRect();
        const box = el.getBoundingClientRect();
        if (box.right > edge.right + 2 || box.bottom > edge.bottom + 2
            || box.left < edge.left - 2 || box.top < edge.top - 2)
          add('clipped-overlay', 'positioned content is cut off by its container', el);
      }
    }
    const under = background(el);
    if (!under || style.webkitBackgroundClip === 'text') { unmeasured++; continue; }
    const front = luminance(over(rgba(style.color), under));
    const back = luminance(under);
    const ratio = (Math.max(front, back) + 0.05) / (Math.min(front, back) + 0.05);
    const needed = size >= 24 || (size >= 18.66 && style.fontWeight >= 700) ? 3 : 4.5;
    const ink = rgba(style.color);
    const gray = (ink[0] + ink[1] + ink[2]) / 3;
    if (chroma(ink) < 0.1 && gray > 64 && gray < 192 && chroma(under) > 0.25)
      add('gray-on-color', 'gray text on a colored background', el);
    if (ratio < needed && !el.closest(':disabled, [aria-disabled="true"]'))
      add('low-contrast', `contrast ${ratio.toFixed(2)}:1, needs ${needed}:1`, el);
  }

  const page = background(document.body);
  if (page) {
    const [r, g, b] = page;
    if (Math.min(r, g, b) > 220 && r >= g && g >= b && r - b >= 8 && r - b <= 40)
      add('cream-background', 'cream or beige page background', document.body);
  }

  const headings = [...document.querySelectorAll('h1, h2, h3')].filter(isShown);
  const running = [...document.querySelectorAll('p, li')].filter(isShown);
  if (headings.length && running.map(el => el.textContent).join('').length >= 200) {
    const bySize = new Map();
    for (const el of running) {
      const size = parseFloat(getComputedStyle(el).fontSize);
      bySize.set(size, (bySize.get(size) || 0) + el.textContent.length);
    }
    const body = [...bySize].sort((a, b) => b[1] - a[1])[0][0];
    const largest = Math.max(...headings.map(
      el => parseFloat(getComputedStyle(el).fontSize)));
    if (largest / body < 1.25)
      add('flat-type-hierarchy', 'headings under 1.25x the body size', headings[0]);
  }

  const numbered = [];
  for (const heading of document.querySelectorAll('h1, h2, h3, h4')) {
    if (!isShown(heading)) continue;
    const box = heading.getBoundingClientRect();
    const before = heading.previousElementSibling;
    const after = heading.nextElementSibling;
    if (before && isShown(before)) {
      const style = getComputedStyle(before);
      const label = before.textContent.trim();
      const edge = before.getBoundingClientRect();
      if (/^(0\d|\d{2})(\s*[./\u2014-].{0,30})?$/.test(label)) numbered.push(before);
      else if (label && label.length < 40 && parseFloat(style.fontSize) <= 14
          && isShouting(style, label) && parseFloat(style.letterSpacing) > 0)
        add('eyebrow-label', 'small capitals label above a heading', before);
      if (edge.width >= 24 && edge.width <= 80 && Math.abs(edge.width - edge.height) < 8
          && parseFloat(style.borderTopLeftRadius) > 0 && label.length <= 2
          && (rgba(style.backgroundColor)[3] || isBoxed(style)))
        add('icon-tile', 'icon in a tile above a heading', before);
      if (after && isShown(after) && heading.tagName !== 'H1') {
        const above = box.top - edge.bottom;
        const below = after.getBoundingClientRect().top - box.bottom;
        if (above >= 0 && below >= 0 && above + 2 < below)
          add('heading-rhythm', 'more space below the heading than above it', heading);
      }
    }
  }
  if (numbered.length >= 2)
    add('numbered-labels', 'numbered section labels', numbered[0]);

  let level = 0;
  for (const heading of document.querySelectorAll('h1, h2, h3, h4, h5, h6')) {
    const next = Number(heading.tagName[1]);
    if (level && next > level + 1)
      add('skipped-heading', `h${level} is followed by h${next}`, heading);
    level = next;
  }
  return {found, unmeasured, untested};
}
