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

class AttributeNode {
  constructor(tag) {
    this.tagName = tag;
    this.textContent = '';
    this.children = [];
    this.dataset = {};
    this.attributes = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attributes[name] = value; }
}

function flushPromises() {
  return new Promise((resolve) => setImmediate(resolve));
}

const doc = { createElement: tag => new AttributeNode(tag) };

module.exports = { Node, doc, flushPromises };
