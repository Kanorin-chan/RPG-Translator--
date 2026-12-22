// The bridge to Python. call(name, ...args) -> Promise of the Api method's JSON result (rejects
// with an Error whose message is Python's). on(type, fn) listens to the events Python pushes
// through window.rpgt.events(list). In the window the backend is window.pywebview.api; in
// dev/index.html it is the stub (window.rpgtStub, loaded first).

const handlers = new Map();   // event type -> Set of fns; '*' gets every event

function backend() {
  const pv = window.pywebview && window.pywebview.api;
  if (pv && Object.keys(pv).length) return pv;      // pywebview fills api before 'pywebviewready'
  return window.rpgtStub || null;
}

export const ready = new Promise((resolve) => {
  const now = backend();
  if (now) resolve(now);
  else window.addEventListener('pywebviewready', () => resolve(backend()), { once: true });
});

export async function call(name, ...args) {
  const api = await ready;
  if (typeof api[name] !== 'function') throw new Error('No such Api method: ' + name);
  return api[name](...args);
}

export function on(type, fn) {
  if (!handlers.has(type)) handlers.set(type, new Set());
  handlers.get(type).add(fn);
  return () => handlers.get(type).delete(fn);
}

function dispatch(ev) {
  for (const key of [ev.type, '*']) {
    for (const fn of [...(handlers.get(key) || [])]) {
      try {
        fn(ev);
      } catch (e) {     // one broken handler must not stop the batch (Python would resend it)
        console.error('rpgt event handler failed:', ev.type, e);
      }
    }
  }
}

// Python's event pump evaluates window.rpgt.events([...]); true tells it the batch was taken
window.rpgt = Object.assign(window.rpgt || {}, {
  events(list) {
    for (const ev of list || []) dispatch(ev);
    return true;
  },
});
