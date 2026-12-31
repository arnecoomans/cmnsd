// Small DOM helpers for cmnsd.js.
// Indentation: 2 spaces. Docs in English.

const bound = new WeakMap();

// once(el, 'filter') - true the first time for this element and key, false
// after: a per-element binder can run again on HTML it has already set up
// (enhance.js) without binding twice.
export function once(el, key) {
  let keys = bound.get(el);
  if (!keys) bound.set(el, (keys = new Set()));
  if (keys.has(key)) return false;
  keys.add(key);
  return true;
}

// closest(event, selector) - the event target's nearest match, or null;
// safe when the target is the document itself (no .closest()).
export function closest(event, selector) {
  const target = event.target;
  return target && target.closest ? target.closest(selector) : null;
}

// confirmed(el) - asks el's data-cmnsd-confirm question, if it has one;
// true when there's none or it was answered yes.
export function confirmed(el) {
  const question = el?.dataset?.cmnsdConfirm;
  return !question || window.confirm(question);
}

// asked(el) - asks el's data-cmnsd-prompt question, if it has one, for an
// answer that goes along as the field data-cmnsd-prompt-name (e.g. why
// something is revoked). null: no question; false: cancelled - the action
// doesn't go ahead; else {name, value}. Left empty, it asks again, saying
// an answer is needed (data-cmnsd-prompt-empty) - an empty answer isn't a
// choice, and stopping silently looked like a broken button.
export function asked(el) {
  const question = el?.dataset?.cmnsdPrompt;
  if (!question) return null;
  const needed = el.dataset.cmnsdPromptEmpty;
  let answer = window.prompt(question);
  while (answer !== null && !answer.trim()) {
    answer = window.prompt(needed ? `${needed}\n\n${question}` : question);
  }
  if (answer === null) return false;
  return { name: el.dataset.cmnsdPromptName || 'answer', value: answer.trim() };
}

// busy(elements, fn) - disables the elements while fn's promise runs, and
// enables them again after (those still on the page). Disabling drops the
// focus, so the one that had it gets it back - typing goes on where it was
// (a picker: the next name).
export async function busy(elements, fn) {
  const list = [...elements];
  const focused = list.find((el) => el === document.activeElement);
  list.forEach((el) => { el.disabled = true; });
  try {
    return await fn();
  } finally {
    list.forEach((el) => { if (el.isConnected) el.disabled = false; });
    // Only when nothing else took the focus meanwhile (it fell to the body).
    if (focused && focused.isConnected && (document.activeElement === document.body || !document.activeElement)) focused.focus();
  }
}
