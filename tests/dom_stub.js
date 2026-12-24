class Node {
  constructor(tagName) {
    this.tagName = tagName;
    this.children = [];
    this.attrs = {};
    this.textContent = '';
    this.className = '';
    this.open = false;
    this.html = '';
    this.dataset = {};
  }
  set innerHTML(value) {
    this.html = value;
    this.children = [new Node('span'), new Node('span'), new Node('span'), new Node('span')];
  }
  get innerHTML() { return this.html; }
  setAttribute(name, value) { this.attrs[name] = value; }
  appendChild(child) { this.children.push(child); return child; }
  append(...nodes) { for (const node of nodes) if (typeof node !== 'string') this.children.push(node); }
  remove() {}
  get classList() { return { add() {}, remove() {} }; }
  replaceChildren() { this.children = []; }
  addEventListener() {}
}

function flushPromises() {
  return new Promise((resolve) => setImmediate(resolve));
}

module.exports = { Node, flushPromises };
