function() {
  // Fixed code in the isolated world; never invoke page-owned hooks or values.
  let nodes = 0, characters = 0, hash = 2166136261, busy = false, limited = false;
  const mix = value => {
    const remaining = 1000000 - characters;
    if (value.length > remaining) limited = true;
    const text = value.slice(0, Math.max(0, remaining));
    characters += text.length;
    for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619);
  };
  const stack = document.body ? [document.body] : [];
  while (stack.length && nodes < 16000 && characters < 1000000) {
    const node = stack.pop();
    nodes++;
    if (node.nodeType === Node.TEXT_NODE) { mix(node.nodeValue); continue; }
    if (node.nodeType === Node.ELEMENT_NODE) {
      const tag = node.localName;
      if (['script', 'style', 'noscript', 'template'].includes(tag)) continue;
      const style = getComputedStyle(node);
      if (node.hidden || node.getAttribute('aria-hidden') === 'true' ||
          style.display === 'none' || style.visibility === 'hidden' ||
          style.contentVisibility === 'hidden') continue;
      mix('<' + tag + '>');
      for (const name of ['href', 'src', 'role', 'aria-label', 'aria-busy', 'alt', 'title']) {
        const value = node.getAttribute(name);
        if (value !== null) { mix(name); mix(value); }
      }
      if (node.getAttribute('aria-busy') === 'true') busy = true;
      if (tag === 'img' && node.loading !== 'lazy' && !node.complete) busy = true;
      if (['input', 'textarea'].includes(tag)) continue;
      if (node.shadowRoot) { stack.push(node.shadowRoot); continue; }
    }
    // Bound the inventory before pushing children, including a hostile wide DOM.
    const children = node.nodeType === Node.ELEMENT_NODE && node.localName === 'slot' ?
      node.assignedNodes({flatten: true}) : node.childNodes;
    const visibleChildren = children.length ? children : node.childNodes;
    const slots = Math.max(0, 16000 - nodes - stack.length);
    if (visibleChildren.length > slots) limited = true;
    for (let i = Math.min(visibleChildren.length, slots) - 1; i >= 0; i--)
      stack.push(visibleChildren[i]);
  }
  if (stack.length) limited = true;
  return JSON.stringify({value: {
    url: location.href.slice(0, 4096), document_id: performance.timeOrigin,
    ready: document.readyState === 'complete' && !busy,
    signature: [hash >>> 0, nodes, characters], limited
  }});
}
