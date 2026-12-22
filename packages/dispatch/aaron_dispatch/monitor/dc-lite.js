// Runs a .dc.html page outside the design canvas: the subset this monitor uses.
// Template: {{ dotted.path }} holes, <sc-for list as>, <sc-if value>, on* handlers.
// Logic: class Component extends DCLogic with state, setState and renderVals().
(function () {
  const template = document.getElementById('dc-template');
  const logic = document.querySelector('script[data-dc-script]');
  if (!template || !logic) return;

  const HOLE = /\{\{\s*([^}]+?)\s*\}\}/g;
  function parts(text) {
    const out = [];
    let last = 0, m;
    HOLE.lastIndex = 0;
    while ((m = HOLE.exec(text))) {
      if (m.index > last) out.push(text.slice(last, m.index));
      out.push({ path: m[1].split('.') });
      last = m.index + m[0].length;
    }
    if (last < text.length) out.push(text.slice(last));
    return out;
  }
  function lookup(path, scope) {
    if (path.length === 1 && (path[0] === 'true' || path[0] === 'false')) return path[0] === 'true';
    for (let i = scope.length - 1; i >= 0; i--) {
      if (path[0] in scope[i]) {
        let v = scope[i];
        for (const key of path) { if (v == null) return undefined; v = v[key]; }
        return v;
      }
    }
    return undefined;
  }
  function value(ps, scope) {
    if (ps.length === 1 && typeof ps[0] !== 'string') return lookup(ps[0].path, scope);
    let s = '';
    for (const p of ps) { const v = typeof p === 'string' ? p : lookup(p.path, scope); s += v == null ? '' : v; }
    return s;
  }

  function compile(node) {
    if (node.nodeType === 3) return node.nodeValue.trim() ? { text: parts(node.nodeValue) } : null;
    if (node.nodeType !== 1) return null;
    const tag = node.localName;
    if (tag === 'helmet') { document.head.append(...node.childNodes); return null; }
    const kids = Array.from(node.childNodes).map(compile).filter(Boolean);
    if (tag === 'sc-for') return { each: parts(node.getAttribute('list') || ''), as: node.getAttribute('as'), kids };
    if (tag === 'sc-if') return { when: parts(node.getAttribute('value') || ''), kids };
    const attrs = [], on = [];
    for (const a of Array.from(node.attributes)) {
      if (a.name.startsWith('hint-')) continue;
      if (/^on[a-z]+$/.test(a.name) && a.value.includes('{{')) on.push([a.name.slice(2), parts(a.value)]);
      else attrs.push([a.name, parts(a.value)]);
    }
    return { tag, ns: node.namespaceURI, attrs, on, kids };
  }

  function build(list, scope, out) {
    for (const n of list) {
      if (n.text) { out.push({ text: String(value(n.text, scope) ?? '') }); continue; }
      if (n.each) {
        const items = value(n.each, scope);
        if (Array.isArray(items)) for (const item of items) build(n.kids, scope.concat({ [n.as]: item }), out);
        continue;
      }
      if (n.when) { if (value(n.when, scope)) build(n.kids, scope, out); continue; }
      const attrs = {}, on = {};
      for (const [name, ps] of n.attrs) attrs[name] = String(value(ps, scope) ?? '');
      for (const [name, ps] of n.on) on[name] = value(ps, scope);
      const kids = [];
      build(n.kids, scope, kids);
      out.push({ tag: n.tag, ns: n.ns, attrs, on, kids });
    }
    return out;
  }

  function listen(el, name) {
    el.__bound.add(name);
    el.addEventListener(name, (e) => { const h = el.__on[name]; if (typeof h === 'function') h(e); });
  }
  function update(el, v) {
    const old = el.__attrs || {};
    for (const name in v.attrs) if (old[name] !== v.attrs[name]) el.setAttribute(name, v.attrs[name]);
    for (const name in old) if (!(name in v.attrs)) el.removeAttribute(name);
    el.__attrs = v.attrs;
    el.__on = v.on;
    for (const name in v.on) if (!el.__bound.has(name)) listen(el, name);
    patch(el, v.kids);
  }
  function create(v) {
    if (v.text !== undefined) return document.createTextNode(v.text);
    const el = document.createElementNS(v.ns, v.tag);
    el.__bound = new Set();
    update(el, v);
    return el;
  }
  function same(dom, v) {
    if (v.text !== undefined) return dom.nodeType === 3;
    return dom.nodeType === 1 && dom.localName === v.tag && dom.namespaceURI === v.ns && !!dom.__bound;
  }
  function patch(parent, kids) {
    let dom = parent.firstChild;
    for (const v of kids) {
      if (dom && same(dom, v)) {
        if (v.text !== undefined) { if (dom.nodeValue !== v.text) dom.nodeValue = v.text; } else update(dom, v);
        dom = dom.nextSibling;
      } else {
        const fresh = create(v);
        if (dom) { const next = dom.nextSibling; parent.replaceChild(fresh, dom); dom = next; } else parent.appendChild(fresh);
      }
    }
    while (dom) { const next = dom.nextSibling; parent.removeChild(dom); dom = next; }
  }

  let queued = false;
  function render() {
    queued = false;
    patch(root, build(tree, [component.renderVals()], []));
  }
  function schedule() {
    if (!queued) { queued = true; requestAnimationFrame(render); }
  }

  class DCLogic {
    constructor() { this.props = {}; }
    setState(next) {
      this.state = Object.assign({}, this.state, typeof next === 'function' ? next(this.state) : next);
      schedule();
    }
  }

  const tree = Array.from(template.content.childNodes).map(compile).filter(Boolean);
  const Component = new Function('DCLogic', logic.textContent + '\nreturn Component;')(DCLogic);
  const component = new Component();
  const declared = JSON.parse(logic.getAttribute('data-props') || '{}');
  for (const key in declared) if (key[0] !== '$' && declared[key] && 'default' in declared[key]) component.props[key] = declared[key].default;
  const asked = new URLSearchParams(location.search).get('view');
  if (declared.startView && (declared.startView.options || []).includes(asked)) component.props.startView = asked;

  const root = document.createElement('div');
  document.body.appendChild(root);
  render();
  window.addEventListener('resize', schedule);

  // Real records: read them again every 20 seconds while the page is visible.
  if (window.DISPATCH) {
    setInterval(() => {
      if (document.hidden) return;
      fetch('/api/runs').then((r) => (r.ok ? r.json() : null)).then((d) => { if (d && d.runs) { window.DISPATCH = d; schedule(); } }).catch(() => {});
    }, 20000);
  }
})();
