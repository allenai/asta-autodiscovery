/* cardview.js: one item of a data bundle drawn as a card, the same on the run page (links.js) and in the
 * PDF frame (card-page.js, view=pdf). Drawn in the AutoDS viewer's own dark style: its panel colour, its
 * section greens, its chip, its fonts (Manrope, PP Telegraf), so the card reads as part of the run.
 *
 * window.DatacardView.card(id, ctx, opt) returns an element. ctx: {cites, sources, finding(id), uses, citedBy, run};
 * opt: {page, pageLabel, close}. The element's controls carry data attributes for the host to handle:
 * data-dcv-close, data-dcv-page="<id>", data-dcv-ctx="<id>", data-dcv-exp="<n>". Text goes in through textContent
 * only; it links nowhere outside the page. Adds its <style> once per document.
 * window.DatacardView.place(box, rect, {side, bounds}) puts the fixed box that holds a card beside what the card is about.
 * window.DatacardView.fill(parent, text, pre) writes a snippet's text: a Markdown table as a table, $math$ as text.
 */
(function () {
  "use strict";
  var WITHHELD = "[removed: result statement]";
  var TOPICS = {
    provenance: "Source", units_and_linkage: "Linkage", sampling_design: "Sampling", measurement: "Measurement",
    codebook: "Codebook", missingness: "Missingness", dependence: "Dependence", limitations: "Limitation",
    analysis_precedents: "Prior analysis"
  };
  // The AutoDS viewer's dark theme, read from its rendered page: panel dark-teal-100 under a cream-4 wash at 12px radius,
  // section titles #0fcb8c and labels #9fead1 (PP Telegraf / Manrope 700), MUI chip #105257, links #b7efdd.
  var CSS = [
    ".dcv{box-sizing:border-box;background:linear-gradient(rgba(250,242,233,.04),rgba(250,242,233,.04)),#0a3235;color:#faf2e9;border:1px solid rgba(250,242,233,.2);border-radius:12px;",
    "box-shadow:0 12px 32px rgba(0,0,0,.45);padding:14px 16px;font:400 14px/1.55 Manrope,Arial,sans-serif;text-align:left;white-space:normal;}",
    ".dcv *{box-sizing:border-box;}",
    ".dcv-head{display:flex;align-items:center;gap:8px;}",
    ".dcv-id{display:inline-flex;align-items:center;height:24px;padding:0 10px;border-radius:16px;background:#105257;color:#faf2e9;font:400 13px/1 Manrope,Arial,sans-serif;flex:none;}",
    ".dcv-id.is-p{background:rgba(15,203,140,.2);}.dcv-id.is-r{background:rgba(240,82,156,.2);}",
    ".dcv-kind{color:#9fead1;font:700 14px/1.4 Manrope,Arial,sans-serif;min-width:0;}",
    ".dcv-x{margin-left:auto;flex:none;width:32px;height:32px;border:1px solid rgba(250,242,233,.2);border-radius:4px;background:none;color:#faf2e9;cursor:pointer;font:400 16px/1 Manrope,Arial,sans-serif;transition:background-color .15s cubic-bezier(.4,0,.2,1);}",
    ".dcv-x:hover{background:rgba(250,242,233,.08);}",
    ".dcv-q{margin:10px 0 0;padding:10px 12px;background:#032629;border-radius:8px;font-size:14px;line-height:1.55;overflow-wrap:anywhere;max-height:42vh;overflow:auto;}",
    ".dcv code{font:13px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;background:rgba(250,242,233,.08);border-radius:4px;padding:0 4px;}",
    ".dcv-q.is-quote::before{content:'\u201C';}.dcv-q.is-quote::after{content:'\u201D';}",
    // What is withheld is red, the removed-sentence red of the reader (varnish error-red-100, #fd4645; 3.6:1 on the
    // card), dashed: a removed sentence's mark, the sentence when a person opens it (one outline around it, with
    // why), a withheld snippet's chip and note.
    ".dcv-rm{display:inline-block;margin:0 2px;padding:0 6px;border:1px dashed #fd4645;border-radius:4px;background:rgba(253,70,69,.12);color:#faf2e9;font:700 13px/1.6 Manrope,Arial,sans-serif;}",
    "button.dcv-rm{cursor:pointer;}button.dcv-rm:hover{background:rgba(253,70,69,.24);}button.dcv-rm[aria-expanded=true]{border-style:solid;}",
    ".dcv-held{display:block;margin:6px 0;padding:6px 10px;border:1px dashed #fd4645;border-radius:8px;}.dcv-held[hidden]{display:none;}",
    ".dcv-held-why{display:block;margin-top:4px;color:rgba(250,242,233,.7);font-size:13px;}",
    ".dcv-meta{color:rgba(250,242,233,.7);font-size:13px;margin-top:8px;}",
    // the item's path: small and muted, on one line, its end kept when it is long (the whole path is its native
    // tooltip, as the reader's title); it never grows, so the card never reflows under the pointer
    ".dcv-path{all:unset;box-sizing:border-box;display:block;max-width:100%;margin-top:6px;color:rgba(250,242,233,.7);font:400 13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;cursor:pointer;text-decoration:underline 1px rgba(15,203,140,.45);text-underline-offset:3px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;direction:rtl;text-align:left;}",
    ".dcv-path>bdi{direction:ltr;unicode-bidi:isolate;}.dcv-path:hover,.dcv-path:focus-visible{color:#faf2e9;}",
    // the two-way switch: one of the viewer's floating boxes (rgb(22,54,56), radius 8), the one on in its chip teal
    ".dcv-seg{display:flex;align-items:center;gap:2px;padding:4px;border-radius:8px;background:rgb(22,54,56);box-shadow:0 4px 16px rgba(0,0,0,.35);pointer-events:auto;}",
    ".dcv-seg button{all:unset;box-sizing:border-box;min-height:32px;padding:0 12px;border-radius:4px;color:#faf2e9;font:400 14px/32px Manrope,Arial,sans-serif;cursor:pointer;transition:background-color .15s cubic-bezier(.4,0,.2,1);}",
    ".dcv-seg button:hover:not(:disabled){background:rgba(250,242,233,.08);}.dcv-seg button[aria-pressed=true]{background:#105257;}",
    ".dcv-seg button:disabled{opacity:.4;cursor:default;}.dcv-seg button:focus-visible{outline:2px solid #0fcb8c;outline-offset:1px;}",
    ".dcv-id.is-w{background:none;border:1px dashed #fd4645;}",
    ".dcv-note{margin-top:8px;padding:6px 12px;border-left:2px dashed #fd4645;color:rgba(250,242,233,.7);font-size:13px;}",
    // a table snippet: the viewer's table (13px, a rule under each row, heads in #9fead1), scrolling sideways in its box
    ".dcv-tbl{overflow-x:auto;scrollbar-width:thin;scrollbar-color:rgba(250,242,233,.2) rgba(250,242,233,.04);white-space:normal;}",
    ".dcv-tbl:focus-visible{outline:2px solid #0fcb8c;outline-offset:2px;border-radius:4px;}",
    ".dcv-tbl table{border-collapse:collapse;margin:0;width:max-content;font:400 13px/1.5 Manrope,Arial,sans-serif;color:#faf2e9;}",
    // a cell is as wide as what it holds, up to 220px, then wraps: a long note does not push the columns off the card
    ".dcv-tbl th,.dcv-tbl td{border:0;border-bottom:1px solid rgba(250,242,233,.1);padding:4px 12px 4px 0;text-align:left;vertical-align:top;white-space:normal;overflow-wrap:normal;max-width:220px;}",
    ".dcv-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;}",
    ".dcv-tbl th{color:#9fead1;font-weight:700;}.dcv-tbl tr:last-child td{border-bottom:0;}",
    ".dcv sup,.dcv sub,.dcv-tbl sup,.dcv-tbl sub{font-size:.75em;line-height:0;}",
    ".dcv-where{display:grid;grid-template-columns:auto 1fr;gap:6px 16px;margin:12px 0 0;font-size:14px;line-height:1.5;}",
    ".dcv-where dt{color:#9fead1;font:700 13px/1.6 Manrope,Arial,sans-serif;}",
    ".dcv-where dd{margin:0;display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 8px;}",
    ".dcv-plain{color:rgba(250,242,233,.7);}.dcv-stage{flex-basis:100%;}",
    ".dcv-sep{color:rgba(250,242,233,.4);}",
    ".dcv-link{all:unset;cursor:pointer;color:#0fcb8c;font-weight:400;text-decoration:underline;text-decoration-color:rgba(15,203,140,.45);text-decoration-thickness:1px;text-underline-offset:3px;}",
    ".dcv-link:hover{color:#6fe0ba;text-decoration-color:#6fe0ba;}",
    ".dcv-link:focus-visible{outline:2px solid #0fcb8c;outline-offset:2px;border-radius:4px;}",
    ".dcv :focus-visible{outline:2px solid #0fcb8c;outline-offset:2px;border-radius:4px;}"
  ].join("\n");

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function button(cls, text, attr, val) {
    var b = el("button", cls, text);
    b.type = "button";
    if (attr) b.setAttribute(attr, val);
    return b;
  }
  function topicTitle(t) {
    return TOPICS[t] || String(t || "other").replace(/_/g, " ").replace(/^./, function (c) { return c.toUpperCase(); });
  }
  // ---- what OCR wrote, made readable: a Markdown table as a table, $math$ as text ----
  var SYM = { pm: "±", mp: "∓", times: "×", div: "÷", cdot: "·", leq: "≤", le: "≤", geq: "≥", ge: "≥", neq: "≠", ne: "≠",
    approx: "≈", sim: "∼", simeq: "≃", equiv: "≡", propto: "∝", circ: "°", degree: "°", infty: "∞", rightarrow: "→", to: "→",
    leftarrow: "←", leftrightarrow: "↔", ldots: "…", dots: "…", cdots: "⋯", prime: "′", sum: "∑", prod: "∏", partial: "∂",
    lt: "<", gt: ">", ll: "≪", gg: "≫", bullet: "•", dagger: "†", ddagger: "‡", ast: "*", star: "⋆",
    alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", varepsilon: "ε", zeta: "ζ", eta: "η", theta: "θ", kappa: "κ",
    lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", rho: "ρ", sigma: "σ", tau: "τ", phi: "φ", chi: "χ", psi: "ψ", omega: "ω",
    Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Pi: "Π", Sigma: "Σ", Phi: "Φ", Omega: "Ω" };
  var WRAP = /\\(?:mathrm|mathbf|mathit|mathsf|mathcal|mathbb|text|textbf|textit|textrm|operatorname|boldsymbol)\s*\{([^{}]*)\}/g;
  // The inside of $...$ as [kind, text] parts, kind "" (plain), "sup" or "sub": \pm and the like as their signs,
  // ^{a} and _{b} raised and lowered, \frac{a}{b} as a/b, \mathrm{X} as X; a command it does not know keeps its
  // name as plain text. No dollar sign or brace is left.
  function mathParts(tex) {
    var s = String(tex).trim(), was;
    do {
      was = s;
      s = s.replace(/\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, "$1/$2").replace(/\\sqrt\s*\{([^{}]*)\}/g, "√$1")
        .replace(/\\(?:wide)?hat\s*\{([^{}]*)\}/g, "$1̂").replace(/\\(?:bar|overline)\s*\{([^{}]*)\}/g, "$1̄").replace(WRAP, "$1");
    } while (s !== was);
    s = s.replace(/\\([A-Za-z]+)/g, function (m, name) { return SYM[name] != null ? SYM[name] : name; })
      .replace(/\\[ ,;:!]|~/g, " ").replace(/\\([%$#&_])/g, "$1").replace(/\^\{?°\}?/g, "°");
    var out = [], re = /([\^_])(?:\{([^{}]*)\}|([^\s{}^_]))/g, last = 0, m;
    function plain(t) { t = t.replace(/[{}\\]/g, ""); if (t) out.push(["", t]); }
    while ((m = re.exec(s))) {
      plain(s.slice(last, m.index));
      out.push([m[1] === "^" ? "sup" : "sub", m[2] != null ? m[2] : m[3]]);
      last = re.lastIndex;
    }
    plain(s.slice(last));
    return out;
  }
  // A text as blocks: a string of prose, or {head, rows} for a Markdown table (lines that start with "|", the
  // second a |---| rule). A column empty in every row is dropped (OCR writes a spanned heading as empty cells).
  function cells(line) {
    return line.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/).map(function (c) { return c.replace(/\\\|/g, "|").replace(/\\n/g, " ").trim(); });
  }
  function blocks(text) {
    var out = [], lines = String(text || "").split("\n"), prose = [];
    function flush() { if (prose.length) out.push(prose.join("\n")); prose = []; }
    for (var i = 0; i < lines.length; i++) {
      var j = i;
      while (j < lines.length && /^\s*\|/.test(lines[j])) j++;
      if (j - i >= 2 && /^\s*\|[\s:|-]+\|?\s*$/.test(lines[i + 1]) && /-/.test(lines[i + 1])) {
        var rows = [cells(lines[i])].concat(lines.slice(i + 2, j).map(cells)), n = 0;
        rows.forEach(function (r) { n = Math.max(n, r.length); });
        var keep = [];
        for (var c = 0; c < n; c++) if (rows.some(function (r) { return r[c]; })) keep.push(c);
        rows = rows.map(function (r) { return keep.map(function (c) { return r[c] || ""; }); });
        flush();
        out.push({ head: rows[0], rows: rows.slice(1) });
        i = j - 1;
      } else prose.push(lines[i]);
    }
    flush();
    return out;
  }
  // Prose into `parent`: the mark of a removed sentence, `code`, and $math$ as text.
  // The mark of a removed sentence. Where the page knows the sentence (`held`: {id, text, why, stage}) the mark is a
  // button: it shows the sentence in place, outlined as withheld with why and what flagged it, and hides it again.
  // The page is for people; the sentence is never written where an agent reads.
  function mark(parent, held) {
    if (!held) return void parent.appendChild(el("span", "dcv-rm", "removed: result statement"));
    // a button that opens the removed sentence's own card (R#), as any citation's: its host opens it, by the mark
    var b = parent.appendChild(button("dcv-rm", "removed: result statement", "data-dcv-held", held.id));
    b.setAttribute("aria-haspopup", "dialog");
    b.setAttribute("aria-expanded", "false");
  }
  // `marks`: {list, n}, the snippet's removed sentences and how many marks have been written so far.
  function inline(parent, text, marks) {
    text.split(WITHHELD).forEach(function (part, i) {
      if (i) mark(parent, marks && marks.list[marks.n++]);
      part.split(/(`[^`]+`|\$[^$\n]{1,200}\$)/).forEach(function (bit) {
        if (/^`[^`]+`$/.test(bit)) parent.appendChild(el("code", null, bit.slice(1, -1)));
        else if (/^\$[^$]+\$$/.test(bit)) {
          var parts = mathParts(bit.slice(1, -1)), before = parent.lastChild;
          // "observation $ ^{a} $": the mark belongs to the word, with no space between
          if (parts.length && parts[0][0] && before && before.nodeType === 3) before.data = before.data.replace(/\s+$/, "");
          parts.forEach(function (p) { parent.appendChild(p[0] ? el(p[0], null, p[1]) : document.createTextNode(p[1])); });
        } else if (bit) parent.appendChild(document.createTextNode(bit));
      });
    });
  }
  function tableEl(t, marks) {
    var wrap = el("div", "dcv-tbl"), table = wrap.appendChild(el("table")), thead = table.appendChild(el("thead")), tbody = table.appendChild(el("tbody"));
    wrap.tabIndex = 0;   // it scrolls sideways: the keyboard can reach it
    wrap.setAttribute("role", "group");
    wrap.setAttribute("aria-label", "Table");
    function row(into, r, th) {
      var tr = into.appendChild(el("tr"));
      r.forEach(function (c, i) {   // every column has a header (an unnamed one is named for a screen reader)
        var d = tr.appendChild(el(th ? "th" : "td"));
        if (th) d.scope = "col";
        if (th && !c) d.appendChild(el("span", "dcv-sr", "Column " + (i + 1))); else inline(d, c, marks);
      });
    }
    row(thead, t.head, true);
    t.rows.forEach(function (r) { row(tbody, r); });
    return wrap;
  }
  // A text into `parent`: its tables as tables, the rest as prose (its white space collapsed unless `pre`).
  // Says whether there was a table.
  function fill(parent, text, pre, removed) {
    var any = false, marks = removed && { list: removed, n: 0 };
    blocks(text).forEach(function (b) {
      if (typeof b !== "string") { any = true; parent.appendChild(tableEl(b, marks)); }
      else inline(parent, pre ? b : b.replace(/\\n/g, " ").replace(/\s+/g, " ").trim(), marks);   // (OCR writes some line breaks as "\n")
    });
    return any;
  }
  function ensureStyle() {
    if (document.querySelector("style[data-dcv]")) return;
    var s = document.createElement("style");
    s.setAttribute("data-dcv", "");
    s.setAttribute("data-datacard-ui", "");
    s.textContent = CSS;
    (document.head || document.documentElement).appendChild(s);
  }

  function card(id, ctx, opt) {
    ensureStyle();
    opt = opt || {};
    var cites = ctx.cites || {}, it = cites[id], f = !it && ctx.finding ? ctx.finding(id) : null;
    var fact = !!(it && (it.measured || id.charAt(0) === "P"));
    var box = el("div", "dcv");
    box.setAttribute("data-datacard-ui", "");
    var head = box.appendChild(el("div", "dcv-head"));
    var held = !!(it && it.withheld);   // a snippet that reports a result: kept from the run, whole
    head.appendChild(el("span", "dcv-id" + (fact ? " is-p" : f ? " is-r" : held ? " is-w" : ""), id));
    head.appendChild(el("span", "dcv-kind", fact ? "Measurement" : f ? "Removed result"
      : it ? (held ? "Withheld · " : "") + topicTitle(it.topic) : "Not in this bundle"));
    if (opt.close) { var x = button("dcv-x", "×", "data-dcv-close", "1"); x.title = "Close"; x.setAttribute("aria-label", "Close"); head.appendChild(x); }
    if (!it && !f) return box;
    // where it is, as a path: the file a citation [E128] stands for, and a link to it at the item
    var where = (it || f).file;
    if (where) {
      var pb = box.appendChild(button("dcv-path", null, "data-dcv-file", id));
      pb.appendChild(el("bdi", null, where + "#" + id));
      pb.title = where + "#" + id;
      pb.setAttribute("aria-label", "Open " + where + " at " + id);
    }

    var page = it ? it.page : f.page, srcKey = it ? it.source : f.source;
    // a snippet (or a removed sentence) is the source's own words: in quotation marks; a measurement is not
    // (a table needs no quotation marks)
    var q = box.appendChild(el("div", "dcv-q"));
    if (!fill(q, it ? it.text : f.text, false, it && it.removed) && !fact) q.className += " is-quote";
    if (it && it.withheld) box.appendChild(el("div", "dcv-note", "Withheld from the run" + (it.why ? ": " + it.why : ".")));
    var n = (ctx.citedBy || {})[id] || 0;

    // Where it is: one block of rows, a label and its links, every link drawn the same.
    var dl = el("dl", "dcv-where");
    function rowOf(label) {
      dl.appendChild(el("dt", null, label));
      return dl.appendChild(el("dd"));
    }
    function sep(dd) { if (dd.childNodes.length) dd.appendChild(el("span", "dcv-sep", "\u00b7")); }
    // a removed sentence: why, in the model's own words, and the stage that flagged it
    if (f && (f.why || f.stage)) {
      var why = rowOf("Why");
      if (f.why) why.appendChild(el("span", null, String(f.why).trim()));
      if (f.stage) why.appendChild(el("span", "dcv-plain dcv-stage", "Flagged by the " + f.stage));
    }
    if (!fact && page != null && opt.page) {                    // (in the reader, the page is on screen)
      var src_ = rowOf("Source");
      src_.appendChild(el("span", "dcv-plain", "p. " + page));
      if (opt.page) { sep(src_); src_.appendChild(button("dcv-link", opt.pageLabel || "View in reader", "data-dcv-page", id)); }
    }
    if (it) {
      var cx = rowOf("Context");
      if (n) cx.appendChild(button("dcv-link", "Cited by " + n + " sentence" + (n > 1 ? "s" : ""), "data-dcv-ctx", id));
      else { cx.appendChild(el("span", "dcv-plain", "Not cited")); sep(cx); cx.appendChild(button("dcv-link", fact ? "Find in measurements" : "Find in snippets", "data-dcv-ctx", id)); }
    }
    var uses = (ctx.uses || {})[id] || [];
    if (it) {
      var ex = rowOf("Experiments");
      // which run's experiments: the run in view (a link into a dataset is read with the latest run on it)
      if (ctx.run) ex.appendChild(el("span", "dcv-plain dcv-run", ctx.run));
      if (!uses.length) { sep(ex); ex.appendChild(el("span", "dcv-plain", "Not cited")); }
      uses.forEach(function (k) {
        sep(ex);
        var b = button("dcv-link", "Experiment " + k, "data-dcv-exp", String(k));
        b.setAttribute("data-dcv-for", id);
        b.title = "Show where experiment " + k + " cites " + id;
        ex.appendChild(b);
      });
    }
    if (dl.childNodes.length) box.appendChild(dl);
    return box;
  }

  // A fixed box holding a card, put by the rectangle of what the card is about. With `side` (a mark of several lines
  // in the reader), beside it where there is room for the card at its width, the side with more room first, so the
  // lines being read stay in view; else under it, or over it where there is more room. Its quote scrolls when no
  // side fits it whole. Never over the rectangle. `bounds` (default: the window) is the area it is kept in.
  function place(pop, r, opt) {
    opt = opt || {};
    var vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight, q = pop.querySelector(".dcv-q");
    var b = opt.bounds || { left: 0, top: 0, right: vw, bottom: vh };
    if (q) q.style.maxHeight = "";
    var want = Math.min(pop.querySelector(".dcv-tbl") ? 720 : 460, vw - 16), MIN = 300;   // a table has more to show
    var right = b.right - r.right - 14, left = r.left - b.left - 14;
    if (opt.side && Math.max(right, left) >= MIN) {
      var w = Math.min(want, Math.max(right, left)), onRight = right >= left;
      pop.style.width = w + "px";
      var room = b.bottom - b.top - 16, extra = pop.offsetHeight - room;
      if (extra > 0 && q) q.style.maxHeight = Math.max(72, q.offsetHeight - extra) + "px";
      var hh = pop.offsetHeight;
      pop.style.left = (onRight ? r.right + 8 : r.left - w - 8) + "px";
      pop.style.top = Math.max(b.top + 8, Math.min(r.top, b.bottom - hh - 8)) + "px";
      return;
    }
    pop.style.width = want + "px";
    var below = b.bottom - r.bottom - 14, above = r.top - b.top - 14, over = pop.offsetHeight - Math.max(below, above);
    if (over > 0 && q) q.style.maxHeight = Math.max(72, q.offsetHeight - over) + "px";
    var h = pop.offsetHeight;
    pop.style.left = Math.max(b.left + 8, Math.min(r.left, b.right - pop.offsetWidth - 8)) + "px";
    pop.style.top = Math.max(b.top + 8, h <= below || below >= above ? r.bottom + 6 : r.top - h - 6) + "px";
  }

  // A switch between two views of one file, floating at the view's top right: the reader's PDF | Markdown and a
  // Markdown file's Markdown | Preview are this one control. `items`: [[value, label], ...]; each button carries
  // `attr`=value for its host to act on, and says whether it is the one on.
  function segment(name, attr, items, on) {
    ensureStyle();
    var box = el("div", "dcv-seg");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", name);
    items.forEach(function (it) {
      var b = box.appendChild(button(null, it[1], attr, it[0]));
      b.setAttribute("aria-pressed", String(it[0] === on));
    });
    return box;
  }

  window.DatacardView = { segment: segment, card: card, place: place, fill: fill, mathParts: mathParts, blocks: blocks, ensureStyle: ensureStyle, topicTitle: topicTitle, WITHHELD: WITHHELD };
})();
