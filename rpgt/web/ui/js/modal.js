// A small modal for pages: ask(...) resolves with the clicked button's value, null on Esc or a
// click outside. title and text are plain text (textContent); items are {label, detail, value}
// rows to choose from (also plain text). menu(anchor, items) is the dropdown for "More" buttons.
import { $ } from './dom.js';
import { layer, stageSize, toStage } from './stage.js';

export function ask({ title, text = '', items = null, buttons = [{ label: 'OK', value: true, cls: 'primary' }] }) {
  return new Promise((resolve) => {
    const veil = document.createElement('div');
    veil.className = 'modal-veil';
    const box = document.createElement('div');
    box.className = 'modal';
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    const h = document.createElement('h2');
    h.textContent = title;
    box.appendChild(h);
    if (text) {
      const p = document.createElement('p');
      p.className = 'muted';
      p.textContent = text;
      box.appendChild(p);
    }
    const close = (value) => {
      document.removeEventListener('keydown', onKey, true);
      veil.remove();
      if (previous && previous.focus) previous.focus();
      resolve(value);
    };
    for (const it of items || []) {
      const b = document.createElement('button');
      b.className = 'bk modal-item';
      const l = document.createElement('span');
      const strong = document.createElement('b');
      strong.textContent = it.label;
      l.appendChild(strong);
      if (it.detail) {
        const d = document.createElement('span');
        d.className = 'faint';
        d.textContent = ' ' + it.detail;
        l.appendChild(d);
      }
      b.appendChild(l);
      b.addEventListener('click', () => close(it.value));
      box.appendChild(b);
    }
    const row = document.createElement('div');
    row.className = 'modal-btns';
    for (const bt of buttons) {
      const b = document.createElement('button');
      b.className = 'btn ' + (bt.cls || '');
      b.textContent = bt.label;
      b.addEventListener('click', () => close(bt.value));
      row.appendChild(b);
    }
    box.appendChild(row);
    veil.appendChild(box);
    veil.addEventListener('mousedown', (e) => { if (e.target === veil) close(null); });
    const onKey = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(null); }
    };
    document.addEventListener('keydown', onKey, true);
    const previous = document.activeElement;
    layer().appendChild(veil);
    const first = $('.modal-item, .btn:last-child', box);
    if (first) first.focus();
  });
}

export const confirmDialog = (title, text, ok = 'OK', cls = 'primary') =>
  ask({ title, text, buttons: [{ label: 'Cancel', value: false, cls: 'ghost' }, { label: ok, value: true, cls }] })
    .then((v) => v === true);

// A dropdown under `anchor`: resolves with the picked item's value, null on Esc or a click
// outside. items: [{label, value, disabled, title}], plain text.
export function menu(anchor, items) {
  for (const old of document.querySelectorAll('.menu')) old.dispatchEvent(new Event('dismiss'));
  return new Promise((resolve) => {
    const m = document.createElement('div');
    m.className = 'menu';
    m.setAttribute('role', 'menu');
    const close = (value) => {
      document.removeEventListener('mousedown', outside, true);
      document.removeEventListener('keydown', onKey, true);
      m.remove();
      resolve(value);
    };
    const outside = (e) => { if (!m.contains(e.target)) close(null); };
    const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(null); } };
    for (const it of items) {
      const b = document.createElement('button');
      b.setAttribute('role', 'menuitem');
      b.textContent = it.label;
      if (it.disabled) b.disabled = true;
      if (it.title) b.title = it.title;
      b.addEventListener('click', () => close(it.value));
      m.appendChild(b);
    }
    m.addEventListener('dismiss', () => close(null));
    layer().appendChild(m);
    const r = anchor.getBoundingClientRect();
    const [right, bottom] = toStage(r.right, r.bottom);    // m is fixed inside the scaled stage
    const [w, h] = stageSize();
    m.style.top = `${Math.max(8, Math.min(bottom + 6, h - m.offsetHeight - 8))}px`;
    m.style.left = `${Math.max(8, Math.min(right - m.offsetWidth, w - m.offsetWidth - 8))}px`;
    document.addEventListener('mousedown', outside, true);
    document.addEventListener('keydown', onKey, true);
    const first = m.querySelector('button:not(:disabled)');
    if (first) first.focus();
  });
}
