class Node {
  constructor(tagName) {
    this.tagName = tagName;
    this.children = [];
    this.attrs = {};
    this.textContent = '';
    this.className = '';
    this.open = false;
    this.dataset = {};
    this.listeners = {};
  }
  setAttribute(name, value) { this.attrs[name] = value; }
  appendChild(child) { this.children.push(child); return child; }
  append(...nodes) { for (const node of nodes) if (typeof node !== 'string') this.children.push(node); }
  replaceChildren() { this.children = []; }
  addEventListener(event, listener) { this.listeners[event] = listener; }
  click() { this.listeners.click(); }
}

function flushPromises() {
  return new Promise((resolve) => setImmediate(resolve));
}

module.exports = { Node, flushPromises };
