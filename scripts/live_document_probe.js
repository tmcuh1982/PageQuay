// Fixed probes evaluated on the live page. No page HTML or image bytes leave the test.
() => {
  const elements = Array.from(document.images);
  const loaded = elements.filter(i => i.complete && i.naturalWidth > 1 && i.naturalHeight > 1);
  const scripts = Array.from(document.scripts);
  const globals = ["jQuery", "elementorFrontend", "Swiper", "gsap", "Vue", "React"]
    .filter(k => ["object", "function"].includes(typeof window[k]) && window[k] !== null);
  return {
    url: location.href,
    title: document.title.slice(0,200),
    links: document.querySelectorAll("a[href]").length,
    scripts: scripts.length, external_scripts: scripts.filter(s => s.src).length,
    runtime_globals: globals, images: elements.length, sized_images: loaded.length,
    iframe_tags: document.querySelectorAll("iframe").length,
    scroll_height: document.documentElement.scrollHeight,
    viewport: [innerWidth, innerHeight]
  };
}
