// The page around the card: the least of Home Assistant it needs, and the look at what it drew.
customElements.define('ha-card', class extends HTMLElement {
  connectedCallback() { this.style.display = 'block'; }
});
customElements.define('ha-icon', class extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'}).innerHTML =
      '<style>:host{display:inline-block;width:var(--mdc-icon-size,24px);height:var(--mdc-icon-size,24px)}</style>';
  }
});

const RealDate = Date;
let now = RealDate.now();
window.Date = class extends RealDate {
  constructor(...args) { super(...(args.length ? args : [now])); }
  static now() { return now; }
};

window.ready = () => Promise.all(['400', '500', '700'].map((weight) => document.fonts.load(`${weight} 16px Roboto`)));

const painted = () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));

let card;
let answers;

const ask = async (message) => {
  switch (message.type) {
    case 'eveus/card_entities': return answers.card;
    case 'eveus/reve_schedules': return answers.schedules;
    case 'history/history_during_period': return answers.history;
    case 'recorder/statistic_during_period': return {change: 123.4};
    default: throw new Error(`the card asked for ${message.type}`);
  }
};

window.show = async (given) => {
  now = given.now;
  answers = given;
  const hass = {
    states: given.states, language: given.language, locale: {language: given.language, time_format: '24'},
    config: {time_zone: 'Europe/Kyiv', unit_system: {temperature: '°C'}}, user: {is_admin: true},
    themes: {darkMode: true}, callWS: ask, callService: async () => {}, formatEntityState: (state) => state.state,
  };
  if (given.fresh) {
    card?.remove();
    localStorage.clear?.();
    card = document.createElement('eveus-card');
    card.setConfig(given.config);
    card.hass = hass;
    document.body.append(card);
    await new Promise((done) => setTimeout(done, 40));
  } else {
    card.hass = hass;
    await new Promise((done) => setTimeout(done, 5));
  }
  await painted();
  return look();
};

const number = (text) => {
  const match = /-?\d+(?:[.,]\d+)?/.exec(text ?? '');
  return match ? Number(match[0].replace(',', '.')) : null;
};

const name = (element) => {
  const known = element.closest('[class]');
  return `${known?.className ?? element.tagName} “${element.innerText?.trim().slice(0, 40) ?? ''}”`.replaceAll('\n', ' ');
};

const visible = (element) => element.checkVisibility({opacityProperty: true, visibilityProperty: true});

// The part of a box left after every clipping element around it.
const clipped = (box, holder, root) => {
  let {left, right, top, bottom} = box;
  for (let around = holder; around && around !== root; around = around.parentElement) {
    const style = getComputedStyle(around);
    if (style.overflowX === 'visible' || style.display === 'inline') continue;
    const edge = around.getBoundingClientRect();
    left = Math.max(left, edge.left); right = Math.min(right, edge.right);
    top = Math.max(top, edge.top); bottom = Math.min(bottom, edge.bottom);
  }
  return {left, right, top, bottom, height: bottom - top};
};

// Boxes of the texts a person reads, each with the element that holds it.
const texts = (root) => {
  const found = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const holder = node.parentElement;
    if (!node.data.trim() || holder.closest('style,option,[aria-hidden=true]') || !visible(holder)) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    for (const box of range.getClientRects()) if (box.width > 1) found.push({holder, box});
  }
  return found;
};

const look = () => {
  const root = card.shadowRoot.querySelector('ha-card');
  const words = texts(root);
  const cut = new Set();
  for (const {holder, box} of words) {
    if (box.left < -0.5 || box.right > innerWidth + 0.5) cut.add(name(holder));
    for (let around = holder; around && around !== root; around = around.parentElement) {
      if (getComputedStyle(around).overflowX === 'visible' || getComputedStyle(around).display === 'inline') continue;
      const edge = around.getBoundingClientRect();
      if (box.right > edge.right + 1.5 || box.left < edge.left - 1.5) cut.add(name(around));
    }
  }
  const overlaps = new Set();
  const seen = words.map(({holder, box}) => ({holder, box: clipped(box, holder, root)}));
  for (const [index, one] of seen.entries()) {
    for (const other of seen.slice(index + 1)) {
      if (one.holder === other.holder) continue;
      const wide = Math.min(one.box.right, other.box.right) - Math.max(one.box.left, other.box.left);
      const high = Math.min(one.box.bottom, other.box.bottom) - Math.max(one.box.top, other.box.top);
      // Line boxes are taller than their letters, so a small vertical touch is no overlap.
      if (wide > 2 && high > 0 && high > 0.4 * Math.min(one.box.height, other.box.height)) {
        overlaps.add(`${name(one.holder)} and ${name(other.holder)}`);
      }
    }
  }
  const state = root.querySelector('.status-state');
  const stop = root.querySelector('[data-status-toggle=stop_charging]');
  const slider = root.querySelector('input[data-slide=current]');
  return {
    text: root.innerText,
    cut: [...cut],
    overlaps: [...overlaps],
    status: ['offline', 'charging', 'paused', 'fault', 'idle'].find((kind) => state?.classList.contains(kind)) ?? null,
    stop: stop && !stop.disabled ? stop.getAttribute('aria-checked') === 'true' : null,
    current: slider && !slider.disabled ? Number(slider.value) : null,
    soc: number(root.querySelector('[data-more-info=soc_percent] .tile-big')?.innerText),
  };
};
