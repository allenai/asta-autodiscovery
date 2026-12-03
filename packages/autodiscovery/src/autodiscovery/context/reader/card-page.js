/* card-page.js: one data card as one document, with its source PDF beside it.
 *
 * The card shown is the one whose version starts with ?v=, else the first.
 *
 * LEFT: one document in four sections, linked together:
 *   Context      tier A, what every agent reads: sentences, each citing the card ([E12], [P3])
 *   Description  tier B, written by code: each data table's size and columns, the codebook the database
 *                stores, and the measurements P1, P2, ...
 *   Literature   tier C: the quotes E1, E2, ... by topic, word for word, each with its source; a sentence
 *                removed because it stated a result shows as [removed: result statement], linked to Findings
 *   Findings     every sentence removed because it states a result: why, by which stage, cut from what
 * A citation goes to its item; hovering one shows its card, with "Open in viewer".
 *
 * RIGHT (opened from a card): the source PDF (pdf.js) with the quote outlined, the other quotes on the
 * page shaded and removed sentences underlined in red; or the page's text. Clicking a quote on the page
 * lists everywhere the card uses it; clicking a removed sentence goes to its finding.
 *
 * The hash (#E48, #P3, #R2) selects an item on load, on every hash change and on a {type: "datacard:show",
 * id} message from a run page (links.js). Card text goes in through textContent only; the only external
 * link is a source's Semantic Scholar URL. Classic script in an IIFE: no globals of its own.
 */
(function () {
  "use strict";

  var TOPICS = [
    ["provenance", "Source"],
    ["units_and_linkage", "Linkage"],
    ["sampling_design", "Sampling"],
    ["measurement", "Measurement"],
    ["codebook", "Codebook"],
    ["missingness", "Missingness"],
    ["dependence", "Dependence"],
    ["limitations", "Limitation"],
    ["analysis_precedents", "Prior analysis"]
  ];
  var WITHHELD = "[removed: result statement]";
  var TRANSCRIBER_MARK = /\[(?:unverified|illegible)\]/g;
  var ID_RE = /^[EPR]\d+$/;
  var MODE_STORE = "datacard.srcmode";

  // auto-discovery's page: this reader in a srcdoc frame (no query of its own) is given its query as DATACARD_PARAMS
  var PARAMS = new URLSearchParams(window.DATACARD_PARAMS || location.search);
  var version = (PARAMS.get("v") || "").toLowerCase();
  // Docked beside an AutoDS run (links.js dock mode): dark, compact, and talking to the run page.
  var EMBED = PARAMS.get("embed") === "1" && window.parent !== window;
  // view=pdf: only the PDF frame (the run page shows each citation's card itself).
  var PDF_ONLY = EMBED && PARAMS.get("view") === "pdf";
  var usesByExp = window.DATACARD_USES || {};   // auto-discovery's page: known before the first draw
  var usesRun = window.DATACARD_RUN || null;      // the run whose experiments those are
  var card = null, cites = {}, sources = {}, citedBy = {}, cutFrom = {}, findings = [];
  var selected = null;
  var viewer = { open: false, source: null, page: null, focus: null, mode: "pdf", zoom: 1 };
  // Beside a run, the PDF is the default; the page's text with its quotes highlighted is a toggle away.
  if (PDF_ONLY) { MODE_STORE += ".run2"; viewer.mode = "pdf"; }
  try { var sm = localStorage.getItem(MODE_STORE); if (sm === "pdf" || sm === "text") viewer.mode = sm; } catch (e) { /* storage blocked */ }
  var $ = function (s) { return document.querySelector(s); };

  /* ---------- DOM helpers ---------- */

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function add(parent) {
    for (var i = 1; i < arguments.length; i++) {
      var c = arguments[i];
      if (c == null || c === false || c === "") continue;
      parent.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return parent;
  }
  function chip(id, text) {
    var a = el("a", "chip " + id.charAt(0), text || id);
    a.setAttribute("href", "#" + id);
    a.setAttribute("data-id", id);
    return a;
  }
  function btn(cls, text, attrs) {
    var b = el("button", cls, text);
    b.type = "button";
    for (var k in attrs || {}) b.setAttribute(k, attrs[k]);
    return b;
  }
  function s2Link(src) {
    var url = src && src.s2 && src.s2.url;
    if (!url || !/^https:\/\/(www\.)?semanticscholar\.org\//.test(url)) return null;
    var a = el("a", "s2", "Semantic Scholar");
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }
  function idNum(id) { return parseInt(id.slice(1), 10); }
  function byId(a, b) { return a.charAt(0) === b.charAt(0) ? idNum(a) - idNum(b) : (a < b ? -1 : 1); }
  function isFact(id) { var it = cites[id]; return !!(it && (it.measured || id.charAt(0) === "P")); }
  function finding(id) { return /^R\d+$/.test(id) ? findings[idNum(id) - 1] : null; }
  function topicTitle(t) {
    for (var i = 0; i < TOPICS.length; i++) if (TOPICS[i][0] === t) return TOPICS[i][1];
    return String(t || "other").replace(/_/g, " ").replace(/^./, function (c) { return c.toUpperCase(); });
  }
  function fail(msg) { var d = $("#docin"); d.textContent = ""; d.appendChild(el("p", "note", msg)); }

  /* ---------- loading ---------- */

  function pick(list) {
    if (!Array.isArray(list) || !list.length) return null;
    if (!version) return list[0];
    for (var i = 0; i < list.length; i++) {
      var c = list[i];
      if (c && typeof c.version === "string" && c.version.toLowerCase().indexOf(version) === 0) return c;
    }
    return null;
  }
  function load() {
    if (window.__datacardAdapt) window.__datacardAdapt();     // a data bundle's files -> AUTODISCOVERY_CARDS
    if (Array.isArray(window.AUTODISCOVERY_CARDS)) {
      var c = pick(window.AUTODISCOVERY_CARDS);
      if (c) start(c); else fail("This page holds no card with version " + version + ".");
      return;
    }
    if (!/^[0-9a-f]{6,64}$/.test(version)) { fail("No card version given. Open this page as card.html?v=<version>#<ID>."); return; }
    // A data bundle (bundle.js); a card from before bundles (card.js) otherwise.
    function tryLoad(files) {
      if (!files.length) { fail("Could not load ../../cards/" + version + "/bundle.js or card.js."); return; }
      var s = document.createElement("script");
      s.src = "../../cards/" + version + "/" + files[0];
      s.onload = function () {
        if (window.__datacardAdapt) window.__datacardAdapt();
        var c = pick(window.AUTODISCOVERY_CARDS);
        if (c) start(c); else fail("cards/" + version + "/" + files[0] + " holds nothing with version " + version + ".");
      };
      s.onerror = function () { tryLoad(files.slice(1)); };
      document.head.appendChild(s);
    }
    tryLoad(["bundle.js", "card.js"]);
  }
  function start(c) {
    card = c;
    cites = card.cites || {};
    sources = card.sources || {};
    findings = (card.results || []).map(function (w, i) { return Object.assign({ id: "R" + (i + 1) }, w); });
    citedBy = {};
    (card.context || []).forEach(function (sec, si) {
      (sec.s || []).forEach(function (sent, ji) {
        (sent.c || []).forEach(function (c) {
          var l = citedBy[c] || (citedBy[c] = []);
          if (!l.some(function (x) { return x[0] === si && x[1] === ji; })) l.push([si, ji]);
        });
      });
    });
    cutFrom = {};
    findings.forEach(function (f) { if (f.excerpt) (cutFrom[f.excerpt] = cutFrom[f.excerpt] || []).push(f.id); });
    render();
    var h = decodeHash();
    if (h) go(h, { quiet: true });
    if (PDF_ONLY) {
      $("#viewer").hidden = false;
      $("#view").classList.add("with-viewer");
      if (!viewer.open) openDoc(null);
    }
    if (EMBED) { try { window.parent.postMessage({ type: "datacard:ready" }, "*"); } catch (e) { /* ignore */ } }
  }

  /* ---------- experiments that cite an item (sent by the run page) ---------- */

  function expLinks(id, cls) {
    var ns = usesByExp[id] || [];
    if (!ns.length || !EMBED) return null;
    var s = el("span", cls || "exps");
    add(s, ns.length > 1 ? "experiments " : "experiment ");
    ns.forEach(function (n, k) { add(s, k ? ", " : "", btn("explink", String(n), { "data-exp": n, title: "Show experiment " + n + " in the run" })); });
    return s;
  }
  function decorateUses() {
    var old = document.querySelectorAll("#docin .exps");
    for (var i = 0; i < old.length; i++) old[i].parentNode.removeChild(old[i]);
    Object.keys(usesByExp).forEach(function (id) {
      var node = document.getElementById(id);
      if (!node) return;
      var where = node.querySelector(".src") || node;
      var l = expLinks(id);
      if (l) add(where, " ", l);
    });
  }

  /* ---------- inline text ---------- */

  // Card IDs in running text become citations: E12, P3, and ranges like E37-38.
  function addLinked(parent, text) {
    var re = /(?<![\w.])([EP])(\d+)(?:(\s*[–—-]\s*)([EP]?)(\d+))?\b/g;
    var last = 0, m;
    while ((m = re.exec(text))) {
      add(parent, text.slice(last, m.index));
      var a = m[1] + m[2];
      add(parent, cites[a] ? chip(a) : a);
      if (m[3] != null) {
        var b = (m[4] || m[1]) + m[5];
        add(parent, m[3], cites[b] ? chip(b, m[4] + m[5]) : m[4] + m[5]);
      }
      last = re.lastIndex;
    }
    add(parent, text.slice(last));
  }

  // Markdown inline: `code`, **bold**, _italic_ (whole words), and citations in the rest.
  function addInline(parent, text) {
    var re = /`([^`]+)`|\*\*([^*]+)\*\*|(?<![\w])_([^_]+)_(?![\w])/g;
    var last = 0, m;
    while ((m = re.exec(text))) {
      addLinked(parent, text.slice(last, m.index));
      if (m[1] != null) parent.appendChild(el("code", null, m[1]));
      else if (m[2] != null) parent.appendChild(el("b", null, m[2]));
      else parent.appendChild(el("i", null, m[3]));
      last = re.lastIndex;
    }
    addLinked(parent, text.slice(last));
  }

  function rmMark(ex) {
    var ids = cutFrom[ex] || [];
    var s = el(ids.length ? "a" : "span", "rm", WITHHELD);
    if (ids.length) { s.setAttribute("href", "#" + ids[0]); s.setAttribute("data-id", ids[0]); }
    s.title = "A sentence that stated a result was removed here" + (ids.length ? ": see Findings." : ".");
    return s;
  }
  function addQuote(parent, text, transcription, ex) {
    var parts = String(text).split(WITHHELD);
    for (var i = 0; i < parts.length; i++) {
      if (i) parent.appendChild(rmMark(ex));
      if (!transcription) { add(parent, parts[i]); continue; }
      var t = parts[i], last = 0, m;
      TRANSCRIBER_MARK.lastIndex = 0;
      while ((m = TRANSCRIBER_MARK.exec(t))) {
        add(parent, t.slice(last, m.index));
        var k = el("span", "tmark", m[0]);
        k.title = "Added by the transcriber: a printed item missing from the page's text, so not checked";
        parent.appendChild(k);
        last = TRANSCRIBER_MARK.lastIndex;
      }
      add(parent, t.slice(last));
    }
  }

  /* ---------- Markdown tables ---------- */

  function splitRow(line) {
    var s = line.trim();
    if (s.charAt(0) === "|") s = s.slice(1);
    if (s.slice(-1) === "|" && s.slice(-2, -1) !== "\\") s = s.slice(0, -1);
    var cells = [], cur = "";
    for (var i = 0; i < s.length; i++) {
      var ch = s.charAt(i);
      if (ch === "\\" && s.charAt(i + 1) === "|") { cur += "|"; i++; }
      else if (ch === "|") { cells.push(cur.trim()); cur = ""; }
      else cur += ch;
    }
    cells.push(cur.trim());
    return cells;
  }
  function isSep(line) { return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line); }
  function table(lines, cell) {
    var head = splitRow(lines[0]), body = lines.slice(isSep(lines[1] || "") ? 2 : 1).map(splitRow);
    var wrap = el("div", "scroll"), t = el("table"), thead = el("thead"), tr = el("tr"), tbody = el("tbody");
    // every column has a header (an unnamed one is named for screen readers), so each cell has one
    var ncol = body.reduce(function (n, r) { return Math.max(n, r.length); }, head.length);
    for (var hc = 0; hc < ncol; hc++) {
      var th = el("th"), h = head[hc] || "";
      th.scope = "col";
      if (h.trim()) cell(th, h); else th.appendChild(el("span", "sr", "Column " + (hc + 1)));
      tr.appendChild(th);
    }
    thead.appendChild(tr);
    body.forEach(function (r) {
      var row = el("tr");
      for (var c = 0; c < Math.max(head.length, r.length); c++) { var td = el("td"); cell(td, r[c] || ""); row.appendChild(td); }
      tbody.appendChild(row);
    });
    return add(wrap, add(t, thead, tbody));
  }

  /* ---------- Description: the card's code-written Markdown, compact ---------- */

  // "## X" is a subsection; "### X" starts a run-in paragraph (X in bold, then its text);
  // "- P3: text" is a measurement; tables and paragraphs as usual.
  function renderMarkdown(parent, md) {
    var lines = String(md || "").split("\n"), i = 0, runin = null;
    function para(text) {
      if (runin) { add(runin, " ", ""); addInline(runin, text); return; }
      addInline(parent.appendChild(el("p")), text);
    }
    while (i < lines.length) {
      var l = lines[i];
      if (!l.trim()) { i++; continue; }
      var h = /^(#{2,4})\s+(.*)$/.exec(l);
      if (h) {
        runin = null;
        if (h[1].length === 2) { addInline(parent.appendChild(el("h3")), h[2]); }
        else { runin = parent.appendChild(el("p", "runin")); addInline(runin.appendChild(el("b")), h[2].replace(/:\s*$/, "")); add(runin, " "); }
        i++;
        continue;
      }
      if (/^\s*\|/.test(l)) {
        var rows = [];
        while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++]);
        runin = null;
        parent.appendChild(table(rows, addInline));
        continue;
      }
      if (/^- /.test(l)) {
        var ul = parent.appendChild(el("ul", "facts"));
        runin = null;
        while (i < lines.length && /^- /.test(lines[i])) {
          var f = /^- (P\d+): (.*)$/.exec(lines[i]), li = ul.appendChild(el("li"));
          if (f) { li.id = f[1]; li.className = "fact"; li.setAttribute("data-id", f[1]); add(li, chip(f[1]), " "); addInline(li, f[2]); }
          else addInline(li, lines[i].slice(2));
          i++;
        }
        continue;
      }
      var buf = [];
      while (i < lines.length && lines[i].trim() && !/^(#{2,4}\s|\s*\||- )/.test(lines[i])) buf.push(lines[i++]);
      para(buf.join(" "));
    }
  }

  /* ---------- the document ---------- */

  function section(key, title, note) {
    var s = el("section", "sec sec-" + key);
    s.id = "sec-" + key;
    add(s, el("h2", null, title));
    if (note) s.appendChild(el("p", "lede", note));
    return s;
  }

  function render() {
    document.title = card.title || "Data card";
    $("#title").textContent = card.title || card.id || "Data card";
    var doc = $("#docin");
    doc.textContent = "";

    // Context
    var ctx = section("context", "Context", "What every agent reads. Each sentence cites the card.");
    (card.context || []).forEach(function (sec, si) {
      ctx.appendChild(el("h3", null, sec.h || ""));
      var p = el("p");
      (sec.s || []).forEach(function (sent, ji) {
        var span = el("span", "sent");
        span.id = "s-" + si + "-" + ji;
        var t = sent.t || "";
        addLinked(span, t);
        var missing = (sent.c || []).filter(function (c) { return cites[c] && !new RegExp("(?<![\\w.])" + c + "\\b").test(t); });
        if (missing.length) { add(span, " ["); missing.forEach(function (c, k) { add(span, k ? ", " : "", chip(c)); }); add(span, "]"); }
        if (ji) add(p, " ");
        p.appendChild(span);
      });
      ctx.appendChild(p);
    });
    doc.appendChild(ctx);

    // Description
    var desc = section("description", "Description", "Written by code from the data files, never by a model: the tables, the codebook the database stores, and measurements (P1, P2, ...).");
    renderMarkdown(desc, card.description || "");
    if (!card.description) {
      var facts = Object.keys(cites).filter(isFact).sort(byId);
      var ul = desc.appendChild(el("ul", "facts"));
      facts.forEach(function (id) { var li = ul.appendChild(el("li", "fact")); li.id = id; li.setAttribute("data-id", id); add(li, chip(id), " "); addInline(li, cites[id].text || ""); });
    }
    doc.appendChild(desc);

    // Literature
    var lit = section("literature", "Literature", "Quoted word for word from the source documents, each with its source. Hover a quote's ID for its card; open it in the viewer to see it on the page.");
    var ids = Object.keys(cites).filter(function (k) { return !isFact(k); }).sort(byId), groups = {};
    ids.forEach(function (id) { var t = cites[id].topic || "other"; (groups[t] = groups[t] || []).push(id); });
    var order = TOPICS.map(function (t) { return t[0]; }).concat(Object.keys(groups).filter(function (k) { return !TOPICS.some(function (t) { return t[0] === k; }); }));
    order.forEach(function (t) {
      if (!groups[t]) return;
      var h = el("h3", null, topicTitle(t));
      h.id = "t-" + t;
      lit.appendChild(h);
      groups[t].forEach(function (id) { lit.appendChild(renderQuote(id)); });
    });
    doc.appendChild(lit);

    // Findings
    var fs = section("findings", "Findings", "Sentences removed because they state a result. No agent saw them.");
    var ol = fs.appendChild(el("ol", "findings"));
    findings.forEach(function (f) {
      var li = ol.appendChild(el("li", "finding"));
      li.id = f.id;
      li.setAttribute("data-id", f.id);
      add(li, el("span", "ftext", f.text || ""));
      var m = add(el("div", "fmeta"), f.why || "");
      var by = f.by === "filter" ? "findings filter" : "findings audit" + (f.round ? ", round " + f.round : "");
      add(m, " · ", by, " · ");
      if (f.excerpt && cites[f.excerpt]) add(m, "cut from ", chip(f.excerpt));
      else add(m, f.where === "context" ? "from the context" : "from the card");
      if (f.page && f.boxes && f.boxes.length && pdfAvailable(f.source)) add(m, " · ", btn("linkish", "show on page " + f.page, { "data-open": f.id }));
      li.appendChild(m);
    });
    if (!findings.length) fs.appendChild(el("p", "note", "No sentence was removed."));
    doc.appendChild(fs);

    // Provenance
    var prov = el("footer", "prov");
    add(prov, add(el("p"), "Card ", el("code", null, String(card.id || "")), ", version ", el("code", "ver", String(card.version || ""))));
    Object.keys(sources).forEach(function (k) {
      var s = sources[k] || {};
      add(prov, add(el("p"), el("b", null, s.label || k), " · ", s.kind || "", " · ", el("code", null, k), " · sha256 ",
        el("code", null, String(s.sha256 || "").slice(0, 12)), s2Link(s) ? " · " : "", s2Link(s)));
    });
    doc.appendChild(prov);
  }

  function renderQuote(id) {
    var it = cites[id], tr = it.origin === "table_transcription";
    var tab = tr || /^\s*\|.*\n\s*\|?\s*:?-{2,}/m.test(String(it.text || ""));    // a table: transcribed, or read as one by OCR
    var q = el(tab ? "div" : "p", "q" + (tab ? " tr" : ""));
    q.id = id;
    q.setAttribute("data-id", id);
    if (tab) {
      if (tr) q.appendChild(el("span", "trlab", "checked transcription of a printed table"));
      var lines = String(it.text || "").split("\n"), buf = [];
      for (var i = 0; i < lines.length; i++) {
        if (/^\s*\|/.test(lines[i]) && isSep(lines[i + 1] || "")) {
          if (buf.length) { addQuote(q.appendChild(el("p")), buf.join("\n"), true, id); buf = []; }
          var rows = [];
          while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++]);
          i--;
          q.appendChild(table(rows, function (c, t) { addQuote(c, t, true, id); }));
        } else if (lines[i].trim()) buf.push(lines[i]);
      }
      if (buf.length) addQuote(q.appendChild(el("p")), buf.join("\n"), true, id);
    } else if (it.withheld === "full") {
      q.appendChild(rmMark(id));
    } else {
      addQuote(q, it.text || "", false, id);
    }
    var src = sources[it.source] || {};
    var s = add(el("span", "src"), " — ", src.label || it.source || "", it.at ? ", " + it.at : "",
      it.section ? " · " + (it.section.length > 60 ? it.section.slice(0, 60) + "…" : it.section) : "", " ");
    add(s, chip(id));
    q.appendChild(s);
    return q;
  }

  /* ---------- selection ---------- */

  function decodeHash() {
    var h = location.hash.slice(1);
    try { h = decodeURIComponent(h); } catch (e) { /* keep raw */ }
    return h;
  }
  function flash(node) {
    if (!node) return;
    node.classList.remove("flash");
    void node.offsetWidth;
    node.classList.add("flash");
  }
  function scrollTo(node) {
    if (!node) return;
    var pane = $("#doc"), pr = pane.getBoundingClientRect(), er = node.getBoundingClientRect();
    pane.scrollTop += er.top - pr.top - pane.clientHeight / 4;
  }
  function sents(id) {
    return (citedBy[id] || []).map(function (x) { return document.getElementById("s-" + x[0] + "-" + x[1]); }).filter(Boolean);
  }
  function select(id) {
    var stale = document.querySelectorAll("#docin .on");
    for (var i = 0; i < stale.length; i++) stale[i].classList.remove("on");
    selected = id;
    var it = document.getElementById(id);
    if (it) it.classList.add("on");
    sents(id).forEach(function (s) { s.classList.add("on"); });
    var chips = document.querySelectorAll('#docin .chip[data-id="' + id + '"]');
    for (var c = 0; c < chips.length; c++) chips[c].classList.add("on");
  }
  // Go to an item in the document: a quote, a measurement, a finding, a context sentence or a section.
  function go(id, opt) {
    opt = opt || {};
    if (!card) return;
    var node = document.getElementById(id);
    if (/^sec-/.test(id) || /^t-/.test(id)) { scrollTo(node); return; }
    if (!node) {
      if (ID_RE.test(id)) {
        var d = $("#docin"), n = d.querySelector(".missing") || d.insertBefore(el("p", "note missing"), d.firstChild);
        n.textContent = "This card version has no item " + id + ".";
        $("#doc").scrollTop = 0;
      }
      return;
    }
    if (/^s-\d+-\d+$/.test(id)) { scrollTo(node); flash(node); return; }
    select(id);
    scrollTo(node);
    if (!opt.quiet) flash(node);
    if (viewer.open && (cites[id] && !isFact(id) || finding(id))) openViewer(id);
    if (!opt.keepHash && decodeHash() !== id) history.replaceState(null, "", "#" + id);
  }

  /* ---------- the card popover ---------- */

  var popTimer = null, popFor = null, popPinned = false, popMark = null;
  var lastMark = null;
  function hidePop() {
    var p = $("#pop"), had = p.contains(document.activeElement);
    p.hidden = true; popFor = null; popPinned = false; popMark = null;
    if (Object.keys(shownHeld).length) { shownHeld = {}; document.querySelectorAll("#vbody .pov").forEach(outline); }
    if (had && lastMark && document.contains(lastMark)) lastMark.focus({ preventScroll: true });     // back to the quote it came from
  }
  // A mark's whole place on the page (every line of it drawn, or its text in the text view), while it is in the
  // panel's view; null once it has scrolled out (or its page has been freed).
  function markRect(id) {
    var body = $("#vbody"), v = body.getBoundingClientRect(), x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    body.querySelectorAll('[data-mark="' + id + '"]').forEach(function (m) {
      var r = m.getBoundingClientRect();
      if (!r.width && !r.height) return;
      x0 = Math.min(x0, r.left); y0 = Math.min(y0, r.top); x1 = Math.max(x1, r.right); y1 = Math.max(y1, r.bottom);
    });
    if (x0 === Infinity || y1 < v.top || y0 > v.bottom) return null;
    return { left: x0, top: y0, right: x1, bottom: y1, width: x1 - x0, height: y1 - y0 };
  }
  // What a card about a mark is put by: the mark's lines, as wide as its page (so a card beside it is in the
  // page's margin, never over the page's text); in the text view, the column of text.
  function besideRect(id) {
    var r = markRect(id), m = r && document.querySelector('#vbody [data-mark="' + id + '"]'), page = m && m.closest(".pstage, .tpage, .ut");
    if (!r || !page) return r;
    var p = page.getBoundingClientRect();
    return { left: Math.min(p.left, r.left), right: Math.max(p.right, r.right), top: r.top, bottom: r.bottom, width: p.width, height: r.height };
  }
  // A card about a mark on the page sits beside the mark (all its lines), not over the lines being read; it is
  // anchored to it: it scrolls with the page and closes once the mark leaves the view. Any other card sits by
  // what it came from.
  function placePop(anchor) {
    var p = $("#pop"), id = anchor.getAttribute && anchor.closest && anchor.closest("#vbody") && anchor.getAttribute("data-mark");
    popMark = id || null;
    var r = (id && besideRect(id)) || anchor.getBoundingClientRect(), v = $("#vbody").getBoundingClientRect();
    p.hidden = false;
    window.DatacardView.place(p, r, id ? { side: true, bounds: { left: v.left, top: v.top, right: v.right, bottom: v.bottom } } : null);
  }
  var anchorQueued = false;
  function anchorPop() {
    if (!popMark || $("#pop").hidden || anchorQueued) return;
    anchorQueued = true;
    requestAnimationFrame(function () {
      anchorQueued = false;
      if (!popMark || $("#pop").hidden) return;
      var r = besideRect(popMark), v = $("#vbody").getBoundingClientRect();
      if (!r) return hidePop();
      window.DatacardView.place($("#pop"), r, { side: true, bounds: { left: v.left, top: v.top, right: v.right, bottom: v.bottom } });
    });
  }
  function cardFor(id) {
    var box = el("div", "pcard");
    var it = cites[id], f = finding(id);
    if (it && !isFact(id)) {
      var src = sources[it.source] || {};
      add(box, add(el("div", "phead"), chip(id), " ", src.label || it.source || "", it.at ? ", " + it.at : ""));
      var q = el("div", "pq is-quote"), t = String(it.text || "");
      addQuote(q, t.length > 420 ? t.slice(0, 420) + "…" : t, it.origin === "table_transcription", id);
      box.appendChild(q);
      var row = el("div", "pbtns");
      if (it.page != null && pdfAvailable(it.source)) row.appendChild(btn("pbtn primary", "Open in viewer", { "data-open": id }));
      row.appendChild(btn("pbtn", "Go to quote", { "data-go": id }));
      var s2 = s2Link(src);
      if (s2) add(row, s2);
      box.appendChild(row);
      var n = (citedBy[id] || []).length;
      box.appendChild(el("div", "pmeta", (n ? "Cited by " + n + " context sentence" + (n > 1 ? "s" : "") : "Not cited in the context") +
        ((cutFrom[id] || []).length ? " · " + cutFrom[id].length + " sentence(s) removed from it" : "")));
      var xl = expLinks(id, "pexps");
      if (xl) box.appendChild(add(el("div", "pmeta"), "Cited in ", xl));
    } else if (it) {
      add(box, add(el("div", "phead"), chip(id), " measured from the data by code"));
      addInline(box.appendChild(el("div", "pq")), it.text || "");
      box.appendChild(add(el("div", "pbtns"), btn("pbtn", "Go to measurement", { "data-go": id })));
      var xp = expLinks(id, "pexps");
      if (xp) box.appendChild(add(el("div", "pmeta"), "Cited in ", xp));
    } else if (f) {
      add(box, el("div", "phead", "Removed: it states a result"));
      box.appendChild(el("div", "pq is-quote", f.text || ""));
      box.appendChild(el("div", "pmeta", f.why || ""));
      var r2 = el("div", "pbtns");
      if (f.page && pdfAvailable(f.source)) r2.appendChild(btn("pbtn primary", "Open in viewer", { "data-open": f.id }));
      r2.appendChild(btn("pbtn", "Go to finding", { "data-go": f.id }));
      box.appendChild(r2);
    }
    return box;
  }
  // In the PDF frame beside a run: the run page's own card (cardview.js), so a box on the page and a citation
  // in the run show the same thing.
  function pdfCard(id) {
    if (!window.DatacardView) return cardFor(id);
    var counts = {};
    Object.keys(citedBy).forEach(function (k) { counts[k] = citedBy[k].length; });
    return window.DatacardView.card(id, { cites: cites, sources: sources, finding: finding, uses: usesByExp, citedBy: counts, run: usesRun },
                                    { close: true, page: viewer.mode === "text", pageLabel: "Show on the PDF page" });   // in the PDF it is on screen
  }
  function usesOf(id) {
    var box = el("div", "pcard");
    add(box, add(el("div", "phead"), chip(id), " in this card"));
    var ul = box.appendChild(el("ul", "uses"));
    function use(target, kind, text) {
      var b = btn("use", null, { "data-go": target });
      add(b, el("b", null, kind), " ", text.length > 140 ? text.slice(0, 140) + "…" : text);
      ul.appendChild(add(el("li"), b));
    }
    if (cites[id]) use(id, "Literature", topicTitle(cites[id].topic) + ": " + String(cites[id].text || "").replace(/\s+/g, " "));
    (citedBy[id] || []).forEach(function (x) { use("s-" + x[0] + "-" + x[1], "Context", card.context[x[0]].s[x[1]].t || ""); });
    (cutFrom[id] || []).forEach(function (r) { use(r, "Findings", finding(r).text || ""); });
    var xu = expLinks(id, "pexps");
    if (xu) box.appendChild(add(el("div", "pmeta"), "Cited in ", xu));
    return box;
  }
  function showPop(anchor, content, pinned) {
    clearTimeout(popTimer);
    var p = $("#pop");
    p.textContent = "";
    p.appendChild(content);
    if (pinned) { p.setAttribute("role", "dialog"); p.setAttribute("aria-label", "Card"); } else p.setAttribute("role", "tooltip");
    popPinned = !!pinned;
    placePop(anchor);
  }

  /* ---------- the viewer: the source PDF or its text ---------- */

  var pdfDocs = {}, renderTask = null, renderToken = null;

  function pdfAvailable(source) {
    var s = sources[source] || {};
    return !!(window.pdfjsLib && (s.pdf || (window.DATACARD_PDFS && window.DATACARD_PDFS[source])));
  }
  function loadPdfData(source) {
    if (window.DATACARD_PDFS && window.DATACARD_PDFS[source]) return Promise.resolve(window.DATACARD_PDFS[source]);
    var file = (sources[source] || {}).pdf;
    return new Promise(function (ok, bad) {
      var s = document.createElement("script");
      s.src = "../../cards/" + version + "/" + file;
      s.onload = function () { var d = window.DATACARD_PDFS && window.DATACARD_PDFS[source]; if (d) ok(d); else bad(new Error(file + " holds no " + source)); };
      s.onerror = function () { bad(new Error("could not load " + file)); };
      document.head.appendChild(s);
    });
  }
  function pdfDoc(source) {
    if (!pdfDocs[source]) {
      pdfDocs[source] = loadPdfData(source).then(function (b64) {
        var bin = atob(b64), bytes = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        return window.pdfjsLib.getDocument({ data: bytes, isEvalSupported: false }).promise;
      });
    }
    return pdfDocs[source];
  }
  function uidFor(source, page) {
    var up = card.unit_pages || {};
    for (var u in up) if (up[u] === page && u.indexOf(source + "#") === 0 && !/\/table$/.test(u)) return u;
    return null;
  }

  function openViewer(id) {
    var it = cites[id] || finding(id);
    if (!it || it.page == null) return;
    viewer.open = true;
    viewer.focus = id;
    viewer.source = it.source;
    viewer.page = it.page;
    $("#viewer").hidden = false;
    $("#view").classList.add("with-viewer");
    renderViewer();
  }
  // A document on its first page, nothing chosen (a run's PDF opened from its file, not from a citation).
  function openDoc(source) {
    if (!sources[source]) source = Object.keys(sources)[0];
    if (!source) return;
    viewer.open = true;
    viewer.focus = null;
    viewer.source = source;
    viewer.page = 1;
    $("#viewer").hidden = false;
    $("#view").classList.add("with-viewer");
    renderViewer();
  }
  function closeViewer() {
    viewer.open = false;
    $("#viewer").hidden = true;
    $("#view").classList.remove("with-viewer");
  }

  // The floating controls' layer over the viewer's page area (kept across redraws of the page).
  function floats() {
    var f = $("#vfloat");
    if (!f) { f = el("div", "vfloat"); f.id = "vfloat"; $("#viewer").appendChild(f); }
    f.textContent = "";
    f.style.top = $("#vbar").offsetHeight + "px";
    return f;
  }
  function renderViewer() {
    var bar = $("#vbar"), body = $("#vbody");
    bar.textContent = "";
    var src = sources[viewer.source] || {}, uid = uidFor(viewer.source, viewer.page);
    var hasPdf = pdfAvailable(viewer.source), mode = hasPdf ? viewer.mode : "text";
    // The same document already in the scroll, at the same size: scroll to the page instead of drawing it again.
    var keep = mode === "pdf" && scroller && scroller.source === viewer.source && scroller.zoom === viewer.zoom &&
               scroller.width === body.clientWidth && body.contains(scroller.wrap) && scroller.n;
    var keepText = mode === "text" && textScroll && textScroll.source === viewer.source && body.contains(textScroll.el) &&
                   (!viewer.focus || !!textScroll.el.querySelector('[data-mark="' + viewer.focus + '"]'));
    if (!keep && !keepText) { body.textContent = ""; if (scroller && scroller.io) scroller.io.disconnect(); scroller = null; textScroll = null; }
    add(bar, btn("vb", "×", { "data-close": "1", title: "Close the viewer", "aria-label": "Close the viewer" }),
      add(el("span", "vlab"), el("b", null, src.label || viewer.source || ""), viewer.focus && !PDF_ONLY ? " · " : "", viewer.focus && !PDF_ONLY ? chip(viewer.focus) : ""));   // beside a run: only the title
    // The bar holds the title; the controls float over the page: the view switch and zoom at the top right, the page
    // at the bottom (with arrows in the text view, which shows one page; the PDF's pages scroll).
    var fl = floats();
    var prev = btn("vb", "‹", { "data-pg": viewer.page - 1, title: "Previous page", "aria-label": "Previous page" }), next = btn("vb", "›", { "data-pg": viewer.page + 1, title: "Next page", "aria-label": "Next page" });
    prev.disabled = viewer.page <= 1;
    var pg = add(el("div", "vfl vpage"), el("span", "pgl", "p. " + viewer.page));
    void prev; void next;
    fl.appendChild(pg);
    // the view's switch: cardview.js's, the same control as a Markdown file's Markdown | Preview
    var seg = window.DatacardView.segment("View", "data-mode", [["pdf", "PDF"], ["text", PDF_ONLY ? "Markdown" : "Text"]], mode);
    seg.querySelector('[data-mode="pdf"]').disabled = !hasPdf;
    var bc = btn("vb", "Copy", { "data-copy": uid || "", title: "Copy this page's text" });
    var maxed = document.documentElement.classList.contains("pdf-max");
    var bm = btn("vb", maxed ? "Restore" : "Expand", { "data-max": "1", title: maxed ? "Show the document beside the page again" : "Give the page the whole panel" });
    bc.disabled = !(uid && card.units && typeof card.units[uid] === "string");
    var zo = btn("vb", "\u2212", { "data-zoom": "out", title: "Zoom out (or pinch)", "aria-label": "Zoom out" });
    var zl = btn("vb zl", Math.round(viewer.zoom * 100) + "%", { "data-zoom": "fit", title: "Fit the page's text to the width" });
    var zi = btn("vb", "+", { "data-zoom": "in", title: "Zoom in (or pinch)", "aria-label": "Zoom in" });
    add(bar, el("span", "vsp"), PDF_ONLY ? null : bc, bm);          // beside a run: no Copy
    var top = fl.appendChild(el("div", "vtop"));
    top.appendChild(seg);
    if (mode === "pdf") {                              // zoom is the PDF's
      var zg = add(el("div", "vfl vzoom"), zo, zl, zi);
      zg.setAttribute("role", "group");
      zg.setAttribute("aria-label", "Zoom");
      top.appendChild(zg);
    }
    if (mode === "pdf") { if (keep) gotoPage(viewer.page); else renderPdf(body, viewer.source, viewer.page); }
    else if (keepText) gotoText(viewer.page);
    else renderTextAll(body, viewer.source, viewer.page);
  }

  // Beside a run, a quote its experiments cite is "used": drawn in Asta pink, the rest of the bundle in green.
  function shown() { return true; }
  function used(id) { return PDF_ONLY && !!(usesByExp[id] && usesByExp[id].length); }
  // Beside a run: a snippet the context cites (it reached what the agents read) is green; any other, grey.
  function inContext(id) { return !PDF_ONLY || !!(citedBy[id] && citedBy[id].length); }
  // A snippet withheld from the run (it reports a result): its own dashed line, whatever cites it.
  function tone(id) { return cites[id] && cites[id].withheld ? " wh" : used(id) ? " used" : inContext(id) ? " ctx" : " idle"; }
  // Which experiments cite what changed (the page's run in view): every page drawn, and the text view, in the
  // new colours.
  function repaint() {
    if (scroller) Object.keys(scroller.slots).forEach(function (k) {
      var sl = scroller.slots[k], ov = sl.querySelector(".pov"), cv = sl.querySelector("canvas");
      if (ov && cv) drawMarks(ov, scroller.source, +k, cv.offsetWidth, cv.offsetHeight);
    });
    if (textScroll && textScroll.el) textScroll.el.querySelectorAll("mark[data-mark]").forEach(function (m) {
      var k = m.getAttribute("data-mark");
      m.classList.remove("wh", "used", "ctx", "idle");
      tone(k).trim().split(" ").forEach(function (c) { if (c) m.classList.add(c); });
    });
  }
  function marksOn(source, page) {
    var out = [];
    Object.keys(cites).forEach(function (k) {
      var c = cites[k];
      if (c.source === source && c.page === page && c.boxes && c.boxes.length && shown(k)) out.push({ id: k, boxes: c.boxes });
    });
    findings.forEach(function (f) {
      if (f.source === source && f.page === page && f.boxes && f.boxes.length && (shown(f.id) || (f.excerpt && shown(f.excerpt))))
        out.push({ id: f.id, boxes: f.boxes, rm: true });
    });
    return out;
  }
  // One box per line of a quote, padded sideways only, so the lines of a quote do not overlap. Each quote is one
  // stop for the keyboard (its first line, a button with a label); its other lines are for the pointer only.
  function drawMarks(ov, source, page, w, h) {
    ov.textContent = "";
    var PADX = 2, drawn = {};
    marksOn(source, page).forEach(function (m) {
      var label = m.rm ? "Removed sentence, states a result: " + String((finding(m.id) || {}).text || "").slice(0, 80)
                       : "Quote " + m.id + (m.id === viewer.focus ? " (open)" : "") + ": show its card";
      var first = true;
      m.boxes.forEach(function (b) {
        // A box another mark of the same kind already drew (several sentences placed by one OCR block) is drawn once;
        // a box over a tenth of the page (a whole block, when the text layer could not place the words) is a bar
        // in the margin beside it, not a fill over it.
        var kind = m.rm ? "rm" : m.id === viewer.focus ? "cur" : "oth";
        var key = kind + ":" + b.map(function (v) { return Math.round(v * 1000); }).join(",");
        if (drawn[key]) return;
        drawn[key] = true;
        // (so is a block of several lines that could not be placed line by line: one underline at its foot would
        // leave its text unmarked)
        var big = (b[2] - b[0]) * (b[3] - b[1]) > 0.1 || (m.boxes.length === 1 && b[3] - b[1] > 0.04);
        var d = el("div", "bx " + kind + (big ? " blk" : "") + (m.rm ? "" : tone(m.id)));
        d.style.left = (b[0] * w - PADX) + "px";
        d.style.top = (b[1] * h) + "px";
        d.style.width = ((b[2] - b[0]) * w + 2 * PADX) + "px";
        d.style.height = ((b[3] - b[1]) * h) + "px";
        d.setAttribute("data-mark", m.id);
        if (first) { d.setAttribute("role", "button"); d.tabIndex = 0; d.setAttribute("aria-label", label); first = false; }
        else d.setAttribute("aria-hidden", "true");
        ov.appendChild(d);
      });
    });
    outline(ov);
  }
  // The open quote (or removed sentence): one outline around its lines, its ID on the outline's top left corner,
  // nothing filled. Drawn from the quote's own boxes, so choosing another quote moves it without the page's marks
  // being drawn again.
  // What a link was followed to (not a quote chosen on the page): marked `followed`, and `flash` the first time it
  // is drawn, so the host's style flashes it once.
  var followedId = null, flashed = true;
  function follow(id) {
    if (id !== followedId) return "";
    var first = !flashed;
    flashed = true;
    return " followed" + (first ? " flash" : "");
  }
  var shownHeld = {};   // removed sentences a person has opened in a card: outlined on their page too
  function outline(ov) {
    ov.querySelectorAll(".bxcur, .bxtag").forEach(function (x) { x.remove(); });
    (viewer.focus ? [viewer.focus] : []).concat(Object.keys(shownHeld)).forEach(function (id, n) {
      var boxes = ov.querySelectorAll('.bx[data-mark="' + id + '"]');
      if (!boxes.length || (n && id === viewer.focus)) return;
      var x0 = Infinity, y0 = Infinity, x1 = 0, y1 = 0, P = 4, cls = finding(id) ? " rm" : tone(id);
      boxes.forEach(function (b) {
        x0 = Math.min(x0, b.offsetLeft); y0 = Math.min(y0, b.offsetTop);
        x1 = Math.max(x1, b.offsetLeft + b.offsetWidth); y1 = Math.max(y1, b.offsetTop + b.offsetHeight);
      });
      var o = el("div", "bxcur" + cls + (n ? "" : follow(id))), tag = el("div", "bxtag", id);
      o.style.left = (x0 - P) + "px";
      o.style.top = (y0 - P) + "px";
      o.style.width = (x1 - x0 + 2 * P) + "px";
      o.style.height = (y1 - y0 + 2 * P) + "px";
      tag.style.left = Math.max(0, x0 - P - 1) + "px";
      tag.style.top = Math.max(0, y0 - P - 19) + "px";
      o.setAttribute("aria-hidden", "true");
      tag.setAttribute("aria-hidden", "true");
      add(ov, o, tag);
    });
  }
  document.addEventListener("dcv:held", function (ev) {
    if (ev.detail.shown) shownHeld[ev.detail.id] = 1; else delete shownHeld[ev.detail.id];
    document.querySelectorAll("#vbody .pov").forEach(outline);
  });
  // The box around a page's text in viewport units at scale 1, with a margin; null when the page has no text layer
  // (a scan without one) or its text is a sliver, so the whole page shows.
  function textBox(tc, base) {
    var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, n = 0;
    ((tc && tc.items) || []).forEach(function (it) {
      if (!it.str || !it.str.trim() || !it.transform) return;
      var e = it.transform[4], f = it.transform[5], h = it.height || Math.abs(it.transform[3]) || 0;
      var a = base.convertToViewportPoint(e, f), b = base.convertToViewportPoint(e + (it.width || 0), f + h);
      x0 = Math.min(x0, a[0], b[0]); x1 = Math.max(x1, a[0], b[0]);
      y0 = Math.min(y0, a[1], b[1]); y1 = Math.max(y1, a[1], b[1]);
      n++;
    });
    if (!n || x1 - x0 < base.width * 0.3) return null;
    var m = base.width * 0.03;
    x0 = Math.max(0, x0 - m); y0 = Math.max(0, y0 - m); x1 = Math.min(base.width, x1 + m); y1 = Math.min(base.height, y1 + m);
    return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
  }
  /* ---------- the PDF: every page in one scroll, drawn as it nears the view ---------- */
  // Each page is fitted to its own text (textBox) at the panel's width times the zoom. A page is a slot of known or
  // estimated size; it is drawn when within a screen or so of the view and freed when it leaves, so a long report
  // stays light. Opening a citation scrolls to its page and puts the quote a third of the way down; the bar's page
  // label follows the scroll.
  var scroller = null;
  // At 100% a page's text is as wide as the panel, up to a comfortable column: a wide screen does not blow it up.
  function fit(width) { return Math.max(200, Math.min(width - 24, 860)); }
  function slotOf(n) { return scroller && scroller.slots[n]; }
  function renderPdf(body, source, page, focal) {
    var token = renderToken = {};
    var wrap = el("div", "pscroll");
    body.appendChild(wrap);
    var st = scroller = { source: source, zoom: viewer.zoom, width: body.clientWidth, wrap: wrap, slots: {}, token: token,
                          target: page, focal: focal || null, io: null, n: 0 };
    pdfDoc(source).then(function (doc) {
      if (renderToken !== token) return null;
      st.doc = doc;
      st.n = doc.numPages;
      return doc.getPage(page).then(function (pg) {
        if (renderToken !== token) return;
        var base = pg.getViewport({ scale: 1 }), w = Math.round(st.zoom * fit(body.clientWidth));
        var h = Math.round(w * base.height / base.width * 0.82);           // an estimate until the page is drawn
        for (var k = 1; k <= doc.numPages; k++) {
          var slot = el("div", "pstage pslot");
          slot.setAttribute("data-page", k);
          slot.style.width = w + "px";
          slot.style.height = h + "px";
          wrap.appendChild(slot);
          st.slots[k] = slot;
        }
        st.io = new IntersectionObserver(function (entries) {
          if (scroller !== st) return;                 // an earlier scroll's watcher
          entries.forEach(function (e) {
            var n = +e.target.getAttribute("data-page");
            if (e.isIntersecting) drawSlot(n);
            else freeSlot(n);
          });
        }, { root: body, rootMargin: "1200px 0px" });
        Object.keys(st.slots).forEach(function (k) { st.io.observe(st.slots[k]); });
        st.slots[page].scrollIntoView({ block: "start" });
        pageLabel();
      });
    }).catch(function (e) {
      var msg = String((e && e.message) || e);
      if (!/cancel/i.test(msg)) body.appendChild(el("p", "note", "The PDF could not be shown: " + msg));
    });
  }
  function drawSlot(n) {
    var st = scroller, slot = slotOf(n);
    if (!slot || slot.getAttribute("data-state")) return;
    slot.setAttribute("data-state", "drawing");
    var token = st.token, body = $("#vbody");
    st.doc.getPage(n).then(function (pg) {
      return pg.getTextContent().then(function (tc) { return [pg, tc]; }, function () { return [pg, null]; });
    }).then(function (got) {
      if (scroller !== st || renderToken !== token || slot.getAttribute("data-state") !== "drawing") return null;
      var pg = got[0], base = pg.getViewport({ scale: 1 });
      if (window.DATACARD_PLACE) window.DATACARD_PLACE(got[1], base, st.source, n);   // auto-discovery's page: lines from the text layer
      // Fit the page's text, not the paper: the box around its text (pdf.js's text layer) plus a small margin.
      var crop = textBox(got[1], base) || { x: 0, y: 0, w: base.width, h: base.height };
      var scale = st.zoom * fit(st.width) / crop.w, vp = pg.getViewport({ scale: scale });
      var dpr = Math.min(2, window.devicePixelRatio || 1);
      var pin = el("div", "ppin"), cv = el("canvas"), ov = el("div", "pov");
      add(pin, cv, ov);
      cv.width = Math.floor(vp.width * dpr);
      cv.height = Math.floor(vp.height * dpr);
      cv.style.width = Math.floor(vp.width) + "px";
      cv.style.height = Math.floor(vp.height) + "px";
      pin.style.width = cv.style.width;
      pin.style.height = cv.style.height;
      pin.style.left = -Math.round(crop.x * scale) + "px";
      pin.style.top = -Math.round(crop.y * scale) + "px";
      slot.textContent = "";
      slot.appendChild(pin);
      slot.style.width = Math.round(crop.w * scale) + "px";
      slot.style.height = Math.round(crop.h * scale) + "px";
      drawMarks(ov, st.source, n, Math.floor(vp.width), Math.floor(vp.height));
      slot.setAttribute("data-state", "drawn");
      if (n === st.target) settle(n);
      return pg.render({ canvasContext: cv.getContext("2d"), viewport: vp, transform: dpr === 1 ? undefined : [dpr, 0, 0, dpr, 0, 0] }).promise;
    }).catch(function (e) {
      if (!/cancel/i.test(String((e && e.message) || e))) slot.setAttribute("data-state", "");
    });
  }
  function freeSlot(n) {
    var slot = slotOf(n);
    if (!slot || slot.getAttribute("data-state") !== "drawn") return;
    slot.textContent = "";                 // keeps its size, so the scroll does not move
    slot.removeAttribute("data-state");
  }
  // The target page is drawn: put its current quote (or the zoom's focal point) where it belongs.
  function settle(n) {
    var st = scroller, slot = slotOf(n), body = $("#vbody");
    st.target = null;
    if (st.focal) {
      var f = st.focal;
      st.focal = null;
      body.scrollTop = slot.offsetTop + f.fy * slot.offsetHeight - f.y;
      body.scrollLeft = slot.offsetLeft + f.fx * slot.offsetWidth - f.x;
      return;
    }
    var cur = slot.querySelector(".bxcur");
    var br = body.getBoundingClientRect();
    if (cur) { var cr = cur.getBoundingClientRect(); body.scrollTop += cr.top - br.top - body.clientHeight / 3; }
    else body.scrollTop += slot.getBoundingClientRect().top - br.top;
    pageLabel();
  }
  // Another quote in the same document: scroll to it, no redraw.
  function gotoPage(n) {
    var st = scroller, slot = slotOf(n);
    if (!slot) return;
    Object.keys(st.slots).forEach(function (k) {        // which quotes are marked depends on the open one: redraw
      var sl = st.slots[k], ov = sl.querySelector(".pov"), cv = sl.querySelector("canvas");
      if (ov && cv) drawMarks(ov, st.source, +k, cv.offsetWidth, cv.offsetHeight);
    });
    $("#vbody").querySelectorAll(".bx").forEach(function (b) {
      if (b.classList.contains("rm")) return;
      var on = b.getAttribute("data-mark") === viewer.focus;
      b.classList.toggle("cur", on);
      b.classList.toggle("oth", !on);
    });
    st.target = n;
    slot.scrollIntoView({ block: "start" });
    if (slot.getAttribute("data-state") === "drawn") settle(n);
  }
  // The page at a third of the way down the panel: the bar's label, and the page the text view opens on.
  function pageLabel() {
    var st = scroller, body = $("#vbody");
    if (!st || !st.n || !body) return;
    var y = body.getBoundingClientRect().top + body.clientHeight / 3, n = viewer.page;
    for (var k = 1; k <= st.n; k++) {
      var r = st.slots[k].getBoundingClientRect();
      if (r.top <= y && r.bottom >= y) { n = k; break; }
    }
    viewer.page = n;
    var lab = $("#vfloat .pgl");
    if (lab) lab.textContent = "p. " + n + " / " + st.n;
  }

  /* ---------- zoom: pinch on a trackpad (ctrl+wheel) or a touch screen, or the bar's − / % / + ---------- */

  var ZMIN = 0.5, ZMAX = 5, zoomTimer = null, zoomFocal = null, zoomFrom = 1;
  // The page under a point, and where in it (fractions), and the point in the panel.
  function focalAt(x, y) {
    var body = $("#vbody"), br = body.getBoundingClientRect(), slots = body.querySelectorAll(".pslot");
    for (var i = 0; i < slots.length; i++) {
      var sr = slots[i].getBoundingClientRect();
      if (sr.top <= y && sr.bottom >= y) {
        return { page: +slots[i].getAttribute("data-page"), fx: Math.max(0, Math.min(1, (x - sr.left) / sr.width)),
                 fy: (y - sr.top) / sr.height, x: x - br.left, y: y - br.top };
      }
    }
    return null;
  }
  // While a gesture runs, the drawn pages are scaled by CSS; when it pauses, they are drawn again at the new size.
  function previewZoom(z, x, y) {
    z = Math.max(ZMIN, Math.min(ZMAX, z));
    var wrap = $("#vbody .pscroll");
    if (!wrap || viewer.mode !== "pdf") return;
    if (!zoomFocal) {
      zoomFocal = focalAt(x, y);
      zoomFrom = viewer.zoom;
      var br = $("#vbody").getBoundingClientRect(), wr = wrap.getBoundingClientRect();
      wrap.style.transformOrigin = (x - wr.left) + "px " + (y - wr.top) + "px";
      void br;
    }
    viewer.zoom = z;
    wrap.style.transform = "scale(" + (z / zoomFrom) + ")";
    var zl = $("#vfloat .zl");
    if (zl) zl.textContent = Math.round(z * 100) + "%";
    clearTimeout(zoomTimer);
    zoomTimer = setTimeout(commitZoom, 180);
  }
  function commitZoom() {
    var f = zoomFocal;
    zoomFocal = null;
    var body = $("#vbody");
    if (scroller && scroller.io) scroller.io.disconnect();
    scroller = null;
    body.textContent = "";
    renderPdf(body, viewer.source, f ? f.page : viewer.page, f);
  }
  function setZoom(z) {
    var body = $("#vbody"), r = body.getBoundingClientRect();
    zoomFocal = focalAt(r.left + r.width / 2, r.top + r.height / 3);
    zoomFrom = viewer.zoom;
    viewer.zoom = Math.max(ZMIN, Math.min(ZMAX, z));
    var zl = $("#vfloat .zl");
    if (zl) zl.textContent = Math.round(viewer.zoom * 100) + "%";
    commitZoom();
  }
  (function gestures() {
    var body = $("#vbody"), labelQueued = false;
    body.addEventListener("scroll", function () {
      if (labelQueued || (!scroller && !textScroll)) return;
      labelQueued = true;
      requestAnimationFrame(function () { labelQueued = false; if (scroller) pageLabel(); else textLabel(); });
    }, { passive: true });
    body.addEventListener("wheel", function (ev) {
      if (!ev.ctrlKey || !viewer.open || viewer.mode !== "pdf") return;     // a trackpad pinch arrives as ctrl+wheel
      ev.preventDefault();
      previewZoom(viewer.zoom * Math.exp(-ev.deltaY * 0.01), ev.clientX, ev.clientY);
    }, { passive: false });
    var t0 = null;
    function dist(t) { var dx = t[0].clientX - t[1].clientX, dy = t[0].clientY - t[1].clientY; return Math.sqrt(dx * dx + dy * dy); }
    body.addEventListener("touchstart", function (ev) {
      if (ev.touches.length === 2 && viewer.mode === "pdf") t0 = { d: dist(ev.touches), z: viewer.zoom };
    }, { passive: true });
    body.addEventListener("touchmove", function (ev) {
      if (!t0 || ev.touches.length !== 2) return;
      ev.preventDefault();
      var mx = (ev.touches[0].clientX + ev.touches[1].clientX) / 2, my = (ev.touches[0].clientY + ev.touches[1].clientY) / 2;
      previewZoom(t0.z * dist(ev.touches) / t0.d, mx, my);
    }, { passive: false });
    body.addEventListener("touchend", function (ev) { if (ev.touches.length < 2) t0 = null; }, { passive: true });
    body.addEventListener("dblclick", function (ev) { if (viewer.mode === "pdf" && !ev.target.closest("[data-mark]")) setZoom(viewer.zoom > 1.01 ? 1 : 2); });
  })();

  // The text view: every page of the document in one scroll, each under a small page marker; the open quote is
  // scrolled to a third of the way down, and the page label follows the scroll.
  var textScroll = null;
  function unitsOf(source) {
    var up = card.unit_pages || {}, out = [];
    Object.keys(up).forEach(function (u) { if (u.indexOf(source + "#") === 0 && !/\/table$/.test(u)) out.push([up[u], u]); });
    return out.sort(function (a, b) { return a[0] - b[0]; });
  }
  function renderTextAll(body, source, page) {
    var all = el("div", "tall");
    var d1 = all.appendChild(el("span", "sr", "A quote the bundle uses: Enter shows its card."));
    d1.id = "markdesc";
    var d2 = all.appendChild(el("span", "sr", "Removed: it states a result. Enter shows why."));
    d2.id = "rmdesc";
    var pages = unitsOf(source);
    if (!pages.length) { body.appendChild(el("p", "note", "This document's text is not included in this card.")); return; }
    pages.forEach(function (pu) {
      var sec = all.appendChild(el("section", "tpage"));
      sec.setAttribute("data-page", pu[0]);
      sec.setAttribute("aria-label", "Page " + pu[0]);
      sec.appendChild(el("div", "tpno", "p. " + pu[0]));
      renderText(sec, pu[1]);
    });
    body.appendChild(all);
    textScroll = { source: source, el: all, n: pages[pages.length - 1][0] };
    gotoText(page);
  }
  function gotoText(page) {
    var body = $("#vbody"), all = textScroll && textScroll.el;
    if (!all) return;
    all.querySelectorAll("mark[data-mark]").forEach(function (m) {
      var on = m.getAttribute("data-mark") === viewer.focus;
      m.classList.toggle("cur", on);
      m.classList.toggle("oth", !on);
      if (on) follow(viewer.focus).split(" ").forEach(function (c) { if (c) m.classList.add(c); });
    });
    var cur = all.querySelector("mark.cur") || all.querySelector('.tpage[data-page="' + page + '"]');
    if (cur) { var br = body.getBoundingClientRect(), cr = cur.getBoundingClientRect(); body.scrollTop += cr.top - br.top - (cur.tagName === "MARK" ? body.clientHeight / 3 : 0); }
    textLabel();
  }
  function textLabel() {
    var body = $("#vbody"), all = textScroll && textScroll.el;
    if (!all || !body) return;
    var y = body.getBoundingClientRect().top + body.clientHeight / 3, n = viewer.page, secs = all.querySelectorAll(".tpage");
    for (var i = 0; i < secs.length; i++) { var r = secs[i].getBoundingClientRect(); if (r.top <= y && r.bottom >= y) { n = +secs[i].getAttribute("data-page"); break; } }
    viewer.page = n;
    var lab = $("#vfloat .pgl");
    if (lab) lab.textContent = "p. " + n + " / " + textScroll.n;
  }
  function renderText(body, uid) {
    var raw = uid != null && card.units ? card.units[uid] : null;
    if (typeof raw !== "string") { body.appendChild(el("p", "note", "This page's text is not included in this card.")); return; }
    var text = raw.replace(/\s+/g, " ");
    // Quote spans are counted in the text with its whitespace collapsed; the page is shown with its own line breaks
    // (paragraphs, table rows), so each collapsed offset is mapped back to the raw text.
    var map = [], ri = 0;
    while (ri < raw.length) {
      map.push(ri);
      if (/\s/.test(raw.charAt(ri))) { while (ri < raw.length && /\s/.test(raw.charAt(ri))) ri++; } else ri++;
    }
    map.push(raw.length);
    function R(a, z) { return raw.slice(map[a], map[z]); }
    var here = Object.keys(cites).filter(function (k) { var x = cites[k]; return x.unit === uid && x.span && x.span.length === 2 && !isFact(k) && shown(k); })
      .sort(function (a, b) { return cites[a].span[0] - cites[b].span[0]; });
    var cut = [];
    findings.forEach(function (f) {
      if (!(shown(f.id) || (f.excerpt && shown(f.excerpt)))) return;
      var q = String(f.text || "").replace(/\s+/g, " ").trim();
      if (q.length < 12) return;
      for (var at = text.indexOf(q); at !== -1; at = text.indexOf(q, at + q.length)) cut.push([at, at + q.length, f.id]);
    });
    cut.sort(function (a, b) { return a[0] - b[0]; });
    // the page's text as cardview.js writes a snippet's: a Markdown table as a table, $math$ as text
    function put(parent, t) { if (t) window.DatacardView.fill(parent, t, true); }
    function emit(parent, a, z) {
      var pos = a;
      cut.forEach(function (r) {
        var ra = Math.max(r[0], pos), rz = Math.min(r[1], z);
        if (rz <= ra) return;
        put(parent, R(pos, ra));
        var sp = el("span", "rmtext", R(ra, rz));
        sp.setAttribute("data-mark", r[2]);
        sp.setAttribute("role", "button");
        sp.tabIndex = 0;
        sp.setAttribute("aria-describedby", "rmdesc");
        parent.appendChild(sp);
        pos = rz;
      });
      put(parent, R(pos, z));
    }
    var ut = el("div", "ut"), last = 0;
    here.forEach(function (k) {
      var a = Math.max(0, cites[k].span[0]), z = Math.min(text.length, cites[k].span[1]);
      if (a < last || z <= a) return;
      emit(ut, last, a);
      var mk = el("mark", (k === viewer.focus ? "cur" : "oth") + tone(k));
      emit(mk, a, z);
      mk.setAttribute("data-mark", k);
      mk.setAttribute("role", "button");
      mk.tabIndex = 0;
      mk.setAttribute("aria-describedby", "markdesc");      // its name is its own text, as OlmoTrace's spans
      ut.appendChild(mk);
      last = z;
    });
    emit(ut, last, text.length);
    body.appendChild(ut);
  }

  function copyText(text, button) {
    function done(ok) { var t = button.textContent; button.textContent = ok ? "Copied" : "Copy failed"; setTimeout(function () { button.textContent = t; }, 1200); }
    function fallback() {
      var ta = el("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      return ok;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(fallback()); });
    else done(fallback());
  }

  /* ---------- theme ---------- */

  var mq = window.matchMedia("(prefers-color-scheme: dark)");
  function isDark() { return (document.documentElement.getAttribute("data-theme") || (mq.matches ? "dark" : "light")) === "dark"; }
  function paintTheme() { $("#themelab").textContent = isDark() ? "Light Mode" : "Dark Mode"; }
  try { var saved = localStorage.getItem("datacard.theme"); if (saved === "dark" || saved === "light") document.documentElement.setAttribute("data-theme", saved); } catch (e) { /* storage blocked */ }
  if (EMBED) { document.documentElement.setAttribute("data-theme", "dark"); document.documentElement.classList.add("embed"); }
  if (PDF_ONLY) document.documentElement.classList.add("pdf-only");
  if (mq.addEventListener) mq.addEventListener("change", paintTheme);
  paintTheme();

  /* ---------- events ---------- */

  document.addEventListener("click", function (ev) {
    var t = ev.target;
    if (t.closest("#theme")) {
      var next = isDark() ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("datacard.theme", next); } catch (e) { /* storage blocked */ }
      paintTheme();
      return;
    }
    if (t.closest("a.s2")) return;
    var sec = t.closest(".secs a");
    if (sec) { ev.preventDefault(); go(sec.getAttribute("href").slice(1)); return; }
    var hb = t.closest("[data-dcv-held]");               // a removed sentence's mark in a card: its own card, there
    if (hb) {
      ev.preventDefault();
      var rid = hb.getAttribute("data-dcv-held"), r = hb.getBoundingClientRect();
      if (!finding(rid)) return;
      showPop({ getBoundingClientRect: function () { return r; } }, pdfCard(rid), true);
      shownHeld = {};
      shownHeld[rid] = 1;   // outlined on its page too
      document.querySelectorAll("#vbody .pov").forEach(outline);
      var cx = document.querySelector("#pop [data-dcv-close]");
      if (cx) cx.focus();
      return;
    }
    if (t.closest("[data-dcv-close]")) { hidePop(); return; }
    var dp = t.closest("[data-dcv-page]");                // from the text view: the snippet on its PDF page
    if (dp) {
      ev.preventDefault();
      hidePop();
      viewer.mode = "pdf";
      try { localStorage.setItem(MODE_STORE, "pdf"); } catch (e) { /* storage blocked */ }
      openViewer(dp.getAttribute("data-dcv-page"));
      return;
    }
    var df = t.closest("[data-dcv-file]");               // the item's own file, in the run page
    if (df) { ev.preventDefault(); hidePop(); try { window.parent.postMessage({ type: "datacard:file", id: df.getAttribute("data-dcv-file") }, "*"); } catch (e) { /* ignore */ } return; }
    var dx = t.closest("[data-dcv-ctx]");               // where the data uses it: shown in the run page's parameters
    if (dx) { ev.preventDefault(); hidePop(); try { window.parent.postMessage({ type: "datacard:ctx", id: dx.getAttribute("data-dcv-ctx") }, "*"); } catch (e) { /* ignore */ } return; }
    var xe = t.closest("[data-exp], [data-dcv-exp]");
    if (xe) { ev.preventDefault(); hidePop(); try { window.parent.postMessage({ type: "datacard:exp", exp: +(xe.getAttribute("data-exp") || xe.getAttribute("data-dcv-exp")), id: xe.getAttribute("data-dcv-for") || null }, "*"); } catch (e) { /* ignore */ } return; }
    var o = t.closest("[data-open]");
    if (o) {
      ev.preventDefault();
      hidePop();
      var oid = o.getAttribute("data-open");
      go(oid, { quiet: true });
      openViewer(oid);
      requestAnimationFrame(function () { scrollTo(document.getElementById(oid)); });
      return;
    }
    var g = t.closest("[data-go]");
    if (g) { ev.preventDefault(); hidePop(); go(g.getAttribute("data-go")); return; }
    if (t.closest("[data-close]")) { document.documentElement.classList.remove("pdf-max"); closeViewer(); return; }
    var zb = t.closest("[data-zoom]");
    if (zb) { var k = zb.getAttribute("data-zoom"); setZoom(k === "fit" ? 1 : k === "in" ? viewer.zoom * 1.25 : viewer.zoom / 1.25); return; }
    if (t.closest("[data-max]")) { document.documentElement.classList.toggle("pdf-max"); renderViewer(); return; }
    var pg = t.closest("[data-pg]");
    if (pg) { viewer.page = +pg.getAttribute("data-pg"); viewer.focus = null; renderViewer(); return; }
    var md = t.closest("[data-mode]");
    if (md) { viewer.mode = md.getAttribute("data-mode"); try { localStorage.setItem(MODE_STORE, viewer.mode); } catch (e) { /* storage blocked */ } renderViewer(); return; }
    var cb = t.closest("[data-copy]");
    if (cb) { var u = cb.getAttribute("data-copy"); if (u && card.units && card.units[u]) copyText(card.units[u].replace(/\s+/g, " "), cb); return; }
    var mk = t.closest("[data-mark]");
    if (mk) {
      var mid = mk.getAttribute("data-mark");
      if (finding(mid) && !PDF_ONLY) { hidePop(); go(mid); return; }
      // the mark chosen is the open one, a removed sentence as a quote: the outline and its ID move to it, and it
      // flashes once (as what a link was followed to)
      viewer.focus = mid;
      followedId = mid; flashed = false;
      var all = document.querySelectorAll("#vbody [data-mark]");
      for (var i = 0; i < all.length; i++) {
        var m = all[i].getAttribute("data-mark");
        if (!all[i].classList.contains("rm") && !all[i].classList.contains("rmtext")) { all[i].classList.toggle("cur", m === mid); all[i].classList.toggle("oth", m !== mid); }
        all[i].classList.remove("flash", "followed");
      }
      document.querySelectorAll("#vbody .pov").forEach(outline);
      if (viewer.mode === "text") follow(mid).split(" ").forEach(function (c) { if (c) document.querySelectorAll('#vbody [data-mark="' + mid + '"]').forEach(function (x) { x.classList.add(c); }); });
      showPop(mk, PDF_ONLY ? pdfCard(mid) : usesOf(mid), true);
      return;
    }
    var c = t.closest("a.chip, a.rm[data-id]");
    if (c) { ev.preventDefault(); go(c.getAttribute("data-id")); showPop(c, cardFor(c.getAttribute("data-id")), true); return; }
    if (!t.closest("#pop")) hidePop();
    var q = t.closest("#docin .q, #docin li.fact, #docin li.finding");
    if (q && !t.closest("a, button") && (!window.getSelection || window.getSelection().isCollapsed)) select(q.getAttribute("data-id"));
  });

  // Hover a citation: its card, after a moment; it stays while the pointer is on it or the card.
  // (and a mark on the page or in its text: the card a click would pin)
  var HOVER = "a.chip, a.rm[data-id], [data-mark]";
  function hoverCard(c) {
    var mark = c.getAttribute("data-mark");
    popFor = mark || c.getAttribute("data-id");
    showPop(c, mark && PDF_ONLY ? pdfCard(mark) : cardFor(popFor), false);
  }
  document.addEventListener("mouseover", function (ev) {
    var c = ev.target.closest && ev.target.closest(HOVER);
    if (c && !c.closest("#pop") && !popPinned) {
      clearTimeout(popTimer);
      popTimer = setTimeout(function () { hoverCard(c); }, 300);
      return;
    }
    if (ev.target.closest && ev.target.closest("#pop")) { clearTimeout(popTimer); return; }
  });
  document.addEventListener("mouseout", function (ev) {
    var from = ev.target.closest && ev.target.closest(HOVER + ", #pop");
    if (!from || popPinned) return;
    var to = ev.relatedTarget && ev.relatedTarget.closest && ev.relatedTarget.closest(HOVER + ", #pop");
    if (to && (to.id === "pop" || to.getAttribute("data-mark") === from.getAttribute("data-mark"))) return;   // another line of the same quote
    clearTimeout(popTimer);
    popTimer = setTimeout(hidePop, 300);
  });
  // The keyboard on a mark: its card, as on hover (Enter pins it and goes into it).
  document.addEventListener("focusin", function (ev) {
    var c = ev.target.closest && ev.target.closest("[data-mark]");
    if (c && !popPinned && c.matches(":focus-visible")) hoverCard(c);
  });
  document.addEventListener("focusout", function (ev) {
    if (!popPinned && ev.target.closest && ev.target.closest("[data-mark]")) hidePop();
  });
  document.addEventListener("keydown", function (ev) {
    var mk = (ev.key === "Enter" || ev.key === " ") && ev.target && ev.target.closest && ev.target.closest("[data-mark]");
    if (mk) {
      ev.preventDefault();
      lastMark = mk;
      mk.click();
      var x = document.querySelector("#pop [data-dcv-close]");
      if (x && !$("#pop").hidden) x.focus();
    }
  });
  document.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { if (!$("#pop").hidden) hidePop(); else if (viewer.open && !PDF_ONLY) closeViewer(); } });
  $("#doc").addEventListener("scroll", function () { if (!popPinned) hidePop(); else if (!$("#pop").hidden) hidePop(); });
  $("#vbody").addEventListener("scroll", anchorPop, { passive: true });   // a card about a mark goes with it

  var resizeTimer = null;
  window.addEventListener("resize", function () {
    if (!viewer.open || viewer.mode !== "pdf") return;
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(renderViewer, 150);
  });
  window.addEventListener("hashchange", function () { var h = decodeHash(); if (h) go(h, { keepHash: true }); });
  // From links.js on a run page: show an item even when the hash did not change.
  window.addEventListener("message", function (ev) {
    var d = ev.data;
    if (!d || typeof d !== "object") return;
    if (d.type === "datacard:uses" && d.uses && typeof d.uses === "object") { usesByExp = d.uses; usesRun = d.run || null; if (card) { decorateUses(); repaint(); } return; }
    if (d.type === "datacard:hide") { hidePop(); return; }
    if (d.type !== "datacard:show") return;
    if (d.id === null) { if (PDF_ONLY) { if (!viewer.open || (d.source && d.source !== viewer.source)) openDoc(d.source); } else go("sec-context"); return; }
    if (typeof d.id !== "string" || !ID_RE.test(d.id)) return;
    if (PDF_ONLY) { hidePop(); followedId = d.id; flashed = false; if ((cites[d.id] && !isFact(d.id)) || finding(d.id)) openViewer(d.id); return; }
    go(d.id);
    // From a run page's citation: a quote (or removed sentence) opens on its page as well. Opening the viewer
    // changes the document's width, so scroll to the item again once the new layout is in.
    if (d.open && ((cites[d.id] && !isFact(d.id)) || finding(d.id))) {
      openViewer(d.id);
      requestAnimationFrame(function () { scrollTo(document.getElementById(d.id)); });
    }
  });

  load();
})();
