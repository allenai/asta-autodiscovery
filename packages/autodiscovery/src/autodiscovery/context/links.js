/* links.js: the citations in AutoDiscovery's viewer (report/graph.html, in the page's frame) as links: underlined
 * as in the page's editor (pink: an experiment cites it; green: the context does; grey: neither), its card on hover
 * (cardview.js, as in the page and the reader), and a click opens it in the page.
 *
 * The prototype's links.js (datacard), its matching, scanning and hit testing as they were; changed are only where
 * its data comes from and what a click does. A page opened from disk cannot reach into its frames, nor they into it,
 * so the page posts the data once the frame has loaded ({type: "autodiscovery:cards", cites, uses, citedBy,
 * cardview}: cardview.js's source, run here) and a click posts {type: "autodiscovery:open", id}, or
 * {type: "autodiscovery:open", id, to: "pdf" | "ctx" | "exp", exp} from the card's own links.
 *
 * WHAT IS LINKED (as the prototype): a token E<n>, P<n> or R<n> that the page defines, with the file named before
 * it ("snippets/sampling.json#"), inside a bracketed group on one line ([E12], [snippets/sampling.json#E50, metadata.json#P44]), within 40 characters of another such token, or
 * near "card", "excerpt" or "data card". Text is matched per block element, joining its text nodes.
 *
 * HOW (non-mutating, as the prototype): React owns the viewer's DOM and re-renders it as experiments are chosen, so
 * nothing in it is changed. Matches are Ranges drawn with the CSS Custom Highlight API; a debounced MutationObserver
 * finds them again after each re-render; pointer handlers on the document find the citation under the pointer.
 */
(function () {
  "use strict";
  if (window.parent === window) return;
  var cites = null, findings = {}, uses = {}, citedBy = {}, run = null;

  var NEAR = 40;
  var TOKEN_RE = /(?<![\w.])([EPR])(\d+)\b/g;
  var RANGE_END_RE = /(?<![\w.])([EPR])(\d+)(\s*[–—-]\s*)(\d+)\b/g;
  var BRACKET_RE = /\[[^\[\]\n]{1,200}\]/g;
  var KEYWORD_RE = /\bcards?\b|\bexcerpts?\b|\bE-|data card/i;
  var QUICK_RE = /[EPR]\d/;
  var BLOCK_SEL = "p,li,dd,dt,td,th,pre,blockquote,h1,h2,h3,h4,h5,h6,div,section,article,aside,header,footer,main,nav,summary,details,figcaption,label,button,body";
  var SKIP_SEL = "script,style,noscript,textarea,input,select,option,template,svg,a[href],[contenteditable=''],[contenteditable='true'],[data-datacard-ui]";
  var TONES = ["pink", "green", "grey"];

  var hasHighlights = !!(window.CSS && CSS.highlights && typeof window.Highlight === "function");

  /* ---------- matching ---------- */

  // Matches in one block's text: [{start, end, id}].
  function findMatches(text) {
    var tokens = [], m;
    TOKEN_RE.lastIndex = 0;
    while ((m = TOKEN_RE.exec(text))) {
      var id = m[1] + m[2];
      if (cites[id]) tokens.push({ start: m.index, end: m.index + m[0].length, id: id });
    }
    RANGE_END_RE.lastIndex = 0;
    while ((m = RANGE_END_RE.exec(text))) {
      var endId = m[1] + m[4];
      var s = m.index + m[1].length + m[2].length + m[3].length;
      if (cites[endId]) tokens.push({ start: s, end: s + m[4].length, id: endId });
      RANGE_END_RE.lastIndex = s; // let the end be the start of a following range
    }
    if (!tokens.length) return tokens;
    tokens.sort(function (a, b) { return a.start - b.start; });

    var brackets = [];
    BRACKET_RE.lastIndex = 0;
    while ((m = BRACKET_RE.exec(text))) brackets.push([m.index, m.index + m[0].length]);

    var out = [];
    for (var i = 0; i < tokens.length; i++) {
      var t = tokens[i], ok = false;
      for (var b = 0; b < brackets.length && !ok; b++) {
        if (t.start > brackets[b][0] && t.end < brackets[b][1]) ok = true;
      }
      if (!ok) {
        var prev = tokens[i - 1], next = tokens[i + 1];
        if ((prev && t.start - prev.end <= NEAR) || (next && next.start - t.end <= NEAR)) ok = true;
      }
      if (!ok) {
        var win = text.slice(Math.max(0, t.start - NEAR), Math.min(text.length, t.end + NEAR));
        if (KEYWORD_RE.test(win)) ok = true;
      }
      if (ok) {   // with the file it names before it ("snippets/sampling.json#E55"), as the page's editor links it
        var file = /[\w.\/-]+#$/.exec(text.slice(Math.max(0, t.start - 80), t.start));
        if (file) t.start -= file[0].length;
        out.push(t);
      }
    }
    return out;
  }

  /* ---------- scanning the page ---------- */

  var entries = [];          // [{range, id}]
  var byNode = new Map();    // text node -> [entry]
  var hovered = null;
  var ui = [];               // elements this script added

  function isUi(node) {
    for (var i = 0; i < ui.length; i++) if (ui[i] === node || ui[i].contains(node)) return true;
    return false;
  }

  function tone(id) { return uses[id] ? "pink" : citedBy[id] ? "green" : "grey"; }

  function scan() {
    if (!document.body || !cites) return;
    var groups = new Map();
    var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
      acceptNode: function (n) {
        var p = n.parentElement;
        if (!p || !n.data) return NodeFilter.FILTER_REJECT;
        if (p.closest(SKIP_SEL)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    var n;
    while ((n = walker.nextNode())) {
      var block = n.parentElement.closest(BLOCK_SEL) || document.body;
      var g = groups.get(block);
      if (!g) { g = { nodes: [], starts: [], text: "" }; groups.set(block, g); }
      g.nodes.push(n);
      g.starts.push(g.text.length);
      g.text += n.data;
    }

    var next = [];
    groups.forEach(function (g) {
      if (!QUICK_RE.test(g.text)) return;
      var ms = findMatches(g.text);
      for (var i = 0; i < ms.length; i++) {
        var a = locate(g, ms[i].start, false), b = locate(g, ms[i].end, true);
        var r = document.createRange();
        try {
          r.setStart(a.node, a.offset);
          r.setEnd(b.node, b.offset);
        } catch (e) { continue; }
        next.push({ range: r, id: ms[i].id, nodes: g.nodes.slice(a.index, b.index + 1) });
      }
    });

    entries = next;
    byNode = new Map();
    entries.forEach(function (e) {
      e.nodes.forEach(function (node) {
        var list = byNode.get(node);
        if (!list) byNode.set(node, (list = []));
        list.push(e);
      });
    });
    if (hasHighlights) {
      var hl = {};
      TONES.forEach(function (t) { hl[t] = new Highlight(); });
      entries.forEach(function (e) { hl[tone(e.id)].add(e.range); });
      TONES.forEach(function (t) { CSS.highlights.set("ad-cite-" + t, hl[t]); });
    }
    if (hovered && entries.indexOf(hovered) === -1) setHover(null);
  }

  // Offset in a group's joined text -> (text node, offset). For an end offset at a
  // node boundary, prefer the end of the earlier node.
  function locate(g, off, isEnd) {
    var lo = 0, hi = g.starts.length - 1;
    while (lo < hi) {
      var mid = (lo + hi + 1) >> 1;
      if (g.starts[mid] < off || (!isEnd && g.starts[mid] === off)) lo = mid; else hi = mid - 1;
    }
    return { node: g.nodes[lo], offset: off - g.starts[lo], index: lo };
  }

  var scanTimer = null;
  function scheduleScan(delay) {
    clearTimeout(scanTimer);
    scanTimer = setTimeout(scan, delay == null ? 150 : delay);
  }

  function onMutations(list) {
    for (var i = 0; i < list.length; i++) {
      var m = list[i];
      if (isUi(m.target)) continue;
      if (m.type === "childList") {
        var all = m.addedNodes.length + m.removedNodes.length, mine = 0, j;
        for (j = 0; j < m.addedNodes.length; j++) if (isUi(m.addedNodes[j]) || ui.indexOf(m.addedNodes[j]) !== -1) mine++;
        for (j = 0; j < m.removedNodes.length; j++) if (ui.indexOf(m.removedNodes[j]) !== -1) mine++;
        if (all && mine === all) continue;
      }
      scheduleScan();
      return;
    }
  }

  /* ---------- hit testing ---------- */

  function caretNode(x, y) {
    if (document.caretPositionFromPoint) {
      var p = document.caretPositionFromPoint(x, y);
      return p ? p.offsetNode : null;
    }
    if (document.caretRangeFromPoint) {
      var r = document.caretRangeFromPoint(x, y);
      return r ? r.startContainer : null;
    }
    return undefined;
  }

  function inRects(range, x, y) {
    var rects = range.getClientRects();
    for (var i = 0; i < rects.length; i++) {
      var r = rects[i];
      if (x >= r.left - 1 && x <= r.right + 1 && y >= r.top - 1 && y <= r.bottom + 1) return true;
    }
    return false;
  }

  function hitTest(x, y) {
    var node = caretNode(x, y);
    var list = node === undefined ? entries : (node && byNode.get(node)) || [];
    for (var i = 0; i < list.length; i++) if (inRects(list[i].range, x, y)) return list[i];
    return null;
  }

  /* ---------- the card, hover, click ---------- */

  function open(msg) { msg.type = "autodiscovery:open"; window.parent.postMessage(msg, "*"); }

  var tip = null, tipTimer = null, overTip = false;
  function viewCtx() { return { cites: cites, sources: {}, uses: uses, citedBy: citedBy, run: run, finding: function (id) { return findings[id] || null; } }; }

  function placeTip(entry) {
    var rects = entry.range.getClientRects();
    tip.style.display = "block";
    window.DatacardView.place(tip, rects.length ? rects[0] : entry.range.getBoundingClientRect());
  }

  function showTip(entry) {
    if (!tip || !window.DatacardView) return;
    tip.textContent = "";
    tip.appendChild(window.DatacardView.card(entry.id, viewCtx(), { close: true, page: true, pageLabel: "View in reader" }));
    placeTip(entry);
  }
  function hideTip() { clearTimeout(tipTimer); if (tip) tip.style.display = "none"; }

  function setHover(entry) {
    if (entry === hovered) return;
    hovered = entry;
    document.documentElement.classList.toggle("ad-cite-pointer", !!entry);
    if (hasHighlights) {
      if (entry) CSS.highlights.set("ad-cite-hover", new Highlight(entry.range));
      else CSS.highlights.delete("ad-cite-hover");
    }
    clearTimeout(tipTimer);
    if (entry) tipTimer = setTimeout(function () { showTip(entry); }, 200);
    else tipTimer = setTimeout(function () { if (!overTip) hideTip(); }, 250);
  }

  var moveQueued = false, lastX = 0, lastY = 0;
  function onMove(ev) {
    lastX = ev.clientX; lastY = ev.clientY;
    if (moveQueued || isUi(ev.target)) return;
    moveQueued = true;
    requestAnimationFrame(function () {
      moveQueued = false;
      setHover(entries.length ? hitTest(lastX, lastY) : null);
    });
  }

  function onClick(ev) {
    if (ev.button !== 0 || isUi(ev.target)) return;
    var sel = window.getSelection && window.getSelection();
    if (sel && !sel.isCollapsed) return; // the user is selecting text
    var hit = entries.length ? hitTest(ev.clientX, ev.clientY) : null;
    if (!hit) return;
    ev.preventDefault();
    ev.stopPropagation();
    hideTip();
    open({ id: hit.id });
  }

  function addUi() {
    var style = document.createElement("style");
    style.setAttribute("data-datacard-ui", "");
    style.textContent = [   // as the page's editor (page.css .cite-*)
      "::highlight(ad-cite-pink){color:#f6a0c6;text-decoration:underline;text-decoration-color:#f0529c;text-decoration-thickness:1px;text-underline-offset:3px;}",
      "::highlight(ad-cite-green){color:#6fe0ba;text-decoration:underline;text-decoration-color:rgba(15,203,140,.7);text-decoration-thickness:1px;text-underline-offset:3px;}",
      "::highlight(ad-cite-grey){color:rgba(250,242,233,.75);text-decoration:underline;text-decoration-color:rgba(250,242,233,.35);text-decoration-thickness:1px;text-underline-offset:3px;}",
      "::highlight(ad-cite-hover){background-color:rgba(240,82,156,.25);}",
      "html.ad-cite-pointer,html.ad-cite-pointer *{cursor:pointer!important;}",
      ".ad-cite-tip{position:fixed;z-index:2147483646;display:none;}"
    ].join("\n");
    document.head.appendChild(style);
    tip = document.createElement("div");
    tip.className = "ad-cite-tip";
    tip.setAttribute("role", "tooltip");
    tip.setAttribute("data-datacard-ui", "");
    tip.addEventListener("mouseenter", function () { overTip = true; clearTimeout(tipTimer); });
    tip.addEventListener("mouseleave", function () { overTip = false; tipTimer = setTimeout(hideTip, 250); });
    tip.addEventListener("click", function (ev) {   // the card's own links (cardview.js's data attributes)
      var t = ev.target.closest ? ev.target : null;
      if (!t) return;
      var x = t.closest("[data-dcv-close]"), pg = t.closest("[data-dcv-page]"), cx = t.closest("[data-dcv-ctx]"), ex = t.closest("[data-dcv-exp]");
      var fl = t.closest("[data-dcv-file]"), hd = t.closest("[data-dcv-held]");
      if (hd) {   // a removed sentence's mark in the card: its own card, in its place
        tip.textContent = "";
        tip.appendChild(window.DatacardView.card(hd.getAttribute("data-dcv-held"), viewCtx(), { close: true, page: true, pageLabel: "View in reader" }));
        return;
      }
      if (fl) { hideTip(); return open({ id: fl.getAttribute("data-dcv-file") }); }   // its file, at it
      if (x) hideTip();
      else if (pg) { hideTip(); open({ id: pg.getAttribute("data-dcv-page"), to: "pdf" }); }
      else if (cx) { hideTip(); open({ id: cx.getAttribute("data-dcv-ctx"), to: "ctx" }); }
      else if (ex) { hideTip(); open({ id: ex.getAttribute("data-dcv-for"), to: "exp", exp: +ex.getAttribute("data-dcv-exp") }); }
    });
    document.body.appendChild(tip);
    ui.push(style, tip);
  }

  window.addEventListener("message", function (ev) {
    var d = ev.data;
    if (ev.source !== window.parent || !d || d.type !== "autodiscovery:cards" || cites) return;
    cites = d.cites || {};
    uses = d.uses || {};
    citedBy = d.citedBy || {};
    findings = d.findings || {};
    run = d.run || null;
    if (d.cardview && !window.DatacardView) {
      var s = document.createElement("script");
      s.setAttribute("data-datacard-ui", "");
      s.textContent = d.cardview;
      document.head.appendChild(s);
    }
    addUi();
    new MutationObserver(onMutations).observe(document.body, { childList: true, subtree: true, characterData: true });
    document.addEventListener("mousemove", onMove, { passive: true });
    document.addEventListener("click", onClick, true);
    window.addEventListener("scroll", function () { setHover(null); hideTip(); }, true);
    scan();
  });
})();
