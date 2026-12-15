"""Structured page snapshot for a planner: interactive elements + viewport/scroll state.

每个交互元素会被打上 data-sky-idx，动作可以直接按 index 引用它，不用依赖容易变的 CSS 选择器。
"""
from __future__ import annotations

from playwright.sync_api import Page

_JS = r"""() => {
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return null;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none' || parseFloat(cs.opacity) === 0) return null;
    if (r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) return null;
    return r;
  };
  const sel = 'a[href],button,input,select,textarea,[role="button"],[role="link"],[role="textbox"],[contenteditable="true"],[tabindex]:not([tabindex="-1"])';
  const out = [];
  let i = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = vis(el);
    if (!r) continue;
    el.setAttribute('data-sky-idx', String(i));
    const text = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.value || el.getAttribute('title') || '')
      .trim().replace(/\s+/g, ' ').slice(0, 120);
    out.push({
      idx: i,
      tag: el.tagName.toLowerCase(),
      text,
      aria: el.getAttribute('aria-label') || null,
      placeholder: el.getAttribute('placeholder') || null,
      href: el.getAttribute('href') || null,
      type: el.getAttribute('type') || null,
      enabled: !el.disabled,
      x: Math.round(r.x + r.width / 2),
      y: Math.round(r.y + r.height / 2),
    });
    i += 1;
    if (out.length >= 300) break;
  }
  return {
    url: location.href,
    title: document.title,
    viewport: { width: innerWidth, height: innerHeight },
    scroll: { x: Math.round(scrollX), y: Math.round(scrollY) },
    elements: out,
  };
}"""


def snapshot(page: Page) -> dict:
    return page.evaluate(_JS)
