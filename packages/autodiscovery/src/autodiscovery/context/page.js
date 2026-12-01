/* The page: the files in #data in a workbench, as the prototype's (datacard workbench.js) has them: an explorer,
 * editor tabs and a renderer per kind of file.
 *
 *   text   Monaco, read-only. A citation ([E55], an older [snippets/sampling.json#E55, metadata.json#P3]) is
 *          coloured (pink: the current run's experiments cite it; green: the description's summary does; grey:
 *          neither; struck through: not in the dataset). Its card (cardview.js, the one the graph and the reader
 *          show) comes on hover, or on Ctrl+K Ctrl+I at the cursor; a click, Enter or F12 opens the file it names (in
 *          that file, its place in the PDF); Shift+F12 lists everywhere it is cited. In an evidence or snippet file,
 *          each item's ID and its "page" open it in the PDF.
 *   pdf    the prototype's PDF reader (reader/card-page.js) in a frame per dataset, kept alive: every page in one
 *          scroll, the passages and removed sentences marked on them, zoom, its text view and its cards.
 *   frame  AutoDiscovery's own viewer (runs/<slug>/report/graph.html) in its embed mode, a frame per run. It is the
 *          run's `experiments` folder's own view: the graph, and with an experiment's folder chosen (or its node)
 *          that experiment's panel.
 *   md     a Markdown file opens as source; "Preview" at its top right shows it rendered, its citations live.
 *   table  the first rows of a data table.  image  a figure.
 *
 * One page holds a workspace: every dataset under data/ and every run under runs/. What depends on a run or a
 * dataset (the cards and their IDs, the pink rule, the editor's colours, the graph, the reader) follows the route:
 * #/runs/<slug>/... is that run and its dataset; #/data/<name>/... is that dataset, read with the run last in view
 * if it used it, else the latest run on it.
 *
 * Every view is a link (#/data/garki/context/evidence.json?cite=E55, #/runs/r1/experiments?exp=3; older links are
 * read too) and a history entry, so Back and Forward move through every open. A file opens in a preview tab that
 * the next one replaces; a double-click keeps it.
 */
(function () {
  "use strict";
  var D = JSON.parse(document.getElementById("data").textContent);
  // An older run's page holds its data (D.files, D.runs, D.datasets). A workspace's page is a shell: its data is in
  // files of their own, loaded as scripts (so the page opens from disk too), each when it is first needed:
  // runs/index.js (every run, and each dataset's files' paths), runs/<slug>/page.js (a run's files) and
  // data/<name>/page.js (a dataset's files, PDFs among them, and its cards). Until a file is loaded the tree
  // knows its paths only (a stub).
  var files = {}, RUNS = {}, DS = D.datasets || {}, WS = !!D.workspace;
  (D.files || []).forEach(function (f) { files[f.path] = f; });
  (D.runs || []).forEach(function (r) { RUNS[r.slug] = r; r.loaded = true; });
  Object.keys(DS).forEach(function (n) { DS[n].loaded = true; });
  if (!WS) files.runs = files.runs || { path: "runs", kind: "runs" };
  var got = {};   // what a data file said, by its key, until its loader takes it
  window.AUTODISCOVERY_PAGE = {
    index: function (x) { got.index = x; },
    runIndex: function () { /* the light line, for runs/index.js; the page reads the run's own */ },
    run: function (x) { got["run:" + x.slug] = x; },
    datasetIndex: function () { /* the light line, for runs/index.js */ },
    dataset: function (x) { got["ds:" + x.name] = x; }
  };
  // A data file, as a script: resolves with what it said (null where it is not there). `fresh`: past any cache.
  function loadData(src, key, fresh) {
    return new Promise(function (ok) {
      var s = document.createElement("script");
      s.src = src + (fresh ? "?t=" + Date.now() : "");
      s.onload = function () { var x = got[key]; delete got[key]; s.remove(); ok(x || null); };
      s.onerror = function () { s.remove(); ok(null); };
      document.head.appendChild(s);
    });
  }
  // runs/index.js: every run's entry (its paths, status, cost, what its experiments cite) and every dataset's paths
  // and latest run. A loaded run whose entry is newer than what was loaded is to be loaded again.
  function applyIndex(x) {
    if (!x) return;
    (x.runs || []).forEach(function (r) {
      var was = RUNS[r.slug];
      if (was && was.loaded && was.updated === r.updated) { r.loaded = true; }
      RUNS[r.slug] = r;
      (r.paths || []).forEach(function (p) { if (!files[p[0]]) files[p[0]] = { path: p[0], kind: p[1], stub: true }; });
    });
    Object.keys(x.datasets || {}).forEach(function (n) {
      var d = DS[n] = DS[n] || { name: n };
      d.run = x.datasets[n].run;
      (x.datasets[n].paths || []).forEach(function (p) { if (!files[p[0]]) files[p[0]] = { path: p[0], kind: p[1], stub: true }; });
    });
    if (x.home && !D.home) D.home = x.home;
  }
  function applyFiles(prefix, list) {
    Object.keys(files).forEach(function (p) { if (p.indexOf(prefix) === 0) delete files[p]; });
    list.forEach(function (f) { files[f.path] = f; if (models[f.path]) { models[f.path].dispose(); delete models[f.path]; } });
  }
  var loads = {};
  function ensureRun(slug, fresh) {
    var r = RUNS[slug];
    if (!WS || !r || r.href || r.changed || (r.loaded && !fresh)) return Promise.resolve();
    var key = "run:" + slug;
    return loads[key] && !fresh ? loads[key] : (loads[key] = loadData("runs/" + encodeURIComponent(slug) + "/page.js", key, fresh).then(function (x) {
      delete loads[key];
      if (!x) return;
      applyFiles("runs/" + slug + "/", x.files || []);
      RUNS[slug].loaded = true;
      if (r.dataset) delete REFS[r.dataset];
    }));
  }
  function ensureDataset(name) {
    var d = DS[name];
    if (!WS || !d || d.loaded) return Promise.resolve();
    var key = "ds:" + name;
    return loads[key] || (loads[key] = loadData("data/" + encodeURIComponent(name) + "/page.js", key).then(function (x) {
      delete loads[key];
      if (!x) return;
      applyFiles("data/" + name + "/", x.files || []);
      Object.assign(d, { cards: x.cards, cited: x.cited, desc: x.desc, reader: x.reader, loaded: true });
      delete REFS[name];
    }));
  }
  // What a path needs loaded: its run, its dataset, and the run a dataset is read with.
  function ensure(path) {
    var run = runOf(path), ds = datasetOf(path), with_ = run || (ds && (cur.run && RUNS[cur.run] && RUNS[cur.run].dataset === ds ? cur.run : DS[ds] && DS[ds].run));
    return Promise.all([with_ ? ensureRun(with_) : null, ds ? ensureDataset(ds) : null]);
  }
  var coarse = matchMedia("(pointer: coarse)").matches, narrow = matchMedia("(max-width: 760px)");
  var $ = function (id) { return document.getElementById(id); };
  var el = function (tag, attrs, text) {
    var e = document.createElement(tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text != null) e.textContent = text;
    return e;
  };
  var START = "runs";

  // ---------------------------------------------------------------- the run and the dataset in view
  // The tree: data/<name>/{context,source,withheld}/ once per dataset, and runs/<slug>/{experiments,intent.md,
  // settings.json,llm_usage_summary.json}/ for each run. The run in view and its dataset decide the cards, the colours and the
  // frames: RUN, GRAPH, DATA, CTX, WH, META, SNIPPETS, EVIDENCE and DESC are theirs, `cards` the dataset's, `uses`
  // what the run's experiments cite.
  var cur = { run: null, ds: null }, RUN = null, GRAPH = null, DATA = null, CTX = null, WH = null, META = null,
      SNIPPETS = null, EVIDENCE = null, DESC = null, cards = {}, uses = {}, cited = {};
  function runOf(path) { var m = /^runs\/([^/]+)/.exec(path); return m && RUNS[m[1]] && !RUNS[m[1]].href ? m[1] : null; }
  function datasetOf(path) {
    var m = /^data\/([^/]+)/.exec(path);
    if (m) return DS[m[1]] ? m[1] : null;
    var r = runOf(path);
    return r ? RUNS[r].dataset || null : null;
  }
  function setScope(run, ds) {
    var changed = run !== cur.run || ds !== cur.ds;
    cur.run = run; cur.ds = ds;
    RUN = run ? "runs/" + run : null;
    GRAPH = RUN && RUN + "/experiments";
    DATA = ds ? "data/" + ds : null;
    CTX = DATA && DATA + "/context"; WH = DATA && DATA + "/withheld";
    META = CTX && CTX + "/metadata.json"; SNIPPETS = CTX && CTX + "/snippets.json"; EVIDENCE = CTX && CTX + "/evidence.json";
    DESC = (ds && DS[ds].desc) || null;
    cards = (ds && DS[ds].cards) || {};
    cited = (ds && DS[ds].cited) || {};
    uses = run && ds && RUNS[run].dataset === ds ? RUNS[run].uses || {} : {};
    if (changed) scopeChanged();
  }
  // The scope of a path: a run's file is that run and its dataset; a dataset's file keeps the run in view if it used
  // that dataset, else the latest run on it; anything else keeps what is in view.
  function scopeTo(path) {
    var run = runOf(path), ds = datasetOf(path);
    if (run) return setScope(run, RUNS[run].dataset || null);
    if (ds) return setScope(cur.run && RUNS[cur.run].dataset === ds ? cur.run : DS[ds].run || null, ds);
    setScope(cur.run, cur.ds);
  }
  var HOME = null, HOME_DS = null;   // the run the page was written for (or the latest), once the runs are known
  function setHome() { HOME = D.home && RUNS[D.home] ? D.home : null; HOME_DS = HOME ? RUNS[HOME].dataset : Object.keys(DS)[0] || null; }
  // A link from before this tree (#/graph, #/experiments/1/plan.md, #/context/..., #/withheld/..., a run's data/, an
  // older dataset's files): where it is now. Read against the run the page was written for.
  function moved(path) {
    var hr = HOME && "runs/" + HOME, hd = HOME_DS && "data/" + HOME_DS, m;
    if (hr && (path === "graph" || path === hr)) return hr + "/experiments";   // (the run itself shows its graph)
    if ((m = /^runs\/([^/]+)\/data(\/.*)?$/.exec(path)) && RUNS[m[1]] && RUNS[m[1]].dataset)   // (when a run held its data; its data's folder was once data/)
      path = "data/" + RUNS[m[1]].dataset + (m[2] || "").replace(/^\/data(\/|$)/, "/source$1");
    if (hd && (m = /^(context\/(data|source|lib)|context|withheld|experiments)(\/.*)?$/.exec(path)))
      path = (m[1] === "experiments" ? hr + "/experiments" : hd + "/" + (m[2] ? (m[2] === "lib" ? "lib" : "source") : m[1])) + (m[3] || "");
    else if (hr && /^(intent\.md|settings\.json)$/.test(path)) path = hr + "/" + path;
    if (files[path]) return path;
    // an older dataset's files, where the build now writes them
    var d = /^(data\/[^/]+)\/(.*)$/.exec(path);
    if (!d) return path;
    var to = /^context\/(snippets\.json|snippets\/.*)$/.test(d[2]) ? "context/evidence.json" : d[2] === "context/context.md" ? "context/metadata.json"
      : d[2] === "withheld/results.md" ? "withheld/results.json" : d[2] === "withheld/snippets.json" ? "withheld/evidence.json" : null;
    if (to && files[d[1] + "/" + to]) return d[1] + "/" + to;
    if (/^context\/snippets\//.test(d[2]) && files[d[1] + "/context/snippets.json"]) return d[1] + "/context/snippets.json";
    return path;
  }

  // ---------------------------------------------------------------- citations
  var REF = "(?:[\\w./-]+#)?([EPR]\\d+)(?:\\.md)?";
  var GROUP = new RegExp("\\[(" + REF + "(?:\\s*[,;]\\s*" + REF + ")*)\\]", "g");
  // The heading after the writer's summary under which the description lists every passage (page.py: ALL_SNIPPETS).
  // Citations after it are the list's own: they are links, but not what "Cited by" counts.
  var ALL_SNIPPETS = /(^|\n|\\n)#{1,6}[ \t]+All snippets[ \t]*(?=\n|\\n|"|$)/i;

  // Each citation in a file's text: {id, start, end}. In brackets anywhere: [E55], [snippets/sampling.json#E55,
  // metadata.json#P3] (`ref`: a citation, listed by Shift+F12; `listed`: in the description's list of every passage).
  // Where an item is defined, its own ID is one too: "uuid": "E55" in an evidence file (with its "page": 24), "id":
  // "E55" in an older snippet file, "id": "R66" and its "uuids" in results.json, ## R3 and "from E55" in results.md.
  function citations(path, text) {
    var out = [], m, r, ds = datasetOf(path), cs = (ds && DS[ds].cards) || {}, base = ds ? "data/" + ds : "\u0000";
    var list = ds && path === DS[ds].desc ? ALL_SNIPPETS.exec(text) : null, listFrom = list ? list.index : Infinity;
    GROUP.lastIndex = 0;
    while ((m = GROUP.exec(text))) {
      var one = new RegExp(REF, "g");
      while ((r = one.exec(m[1]))) out.push({ id: r[1], start: m.index + 1 + r.index, end: m.index + 1 + r.index + r[0].length, ref: true, named: r[0].indexOf(r[1]), listed: m.index > listFrom });   // named: how long the file before the ID is
    }
    function add(id, start, end) { if (cs[id]) out.push({ id: id, start: start, end: end }); }
    var evidence = path === base + "/context/evidence.json" || path === base + "/withheld/evidence.json";
    if (evidence || path === base + "/context/snippets.json" || path.indexOf(base + "/context/snippets/") === 0 || (path.indexOf(base + "/withheld/") === 0 && /\.json$/.test(path))) {
      var ids = /"(id|uuid)": "([ER]\d+)"/g, ats = [];
      while ((m = ids.exec(text))) { var a = m.index + m[1].length + 5; add(m[2], a, a + m[2].length); if (m[2].charAt(0) === "E") ats.push([m.index, m[2]]); }
      var named = /"(?:uuids|from)": \[?\s*"(E\d+)"/g;   // a removed sentence names the passage it came from
      while ((m = named.exec(text))) { var b = m.index + m[0].length - m[1].length - 1; add(m[1], b, b + m[1].length); }
      // a passage's "page" belongs to the item whose id is nearest before it, or (keys in another order) after it
      var pages = /"page": (\d+)/g;
      while ((m = pages.exec(text))) {
        var before = null, after = null;
        for (var i = 0; i < ats.length; i++) { if (ats[i][0] < m.index) before = ats[i]; else { after = ats[i]; break; } }
        var own = before && (!after || text.lastIndexOf("{", m.index) < before[0]) ? before : after;
        if (own && cs[own[1]] && cs[own[1]].pdf) add(own[1], m.index + 8, m.index + 8 + m[1].length);
      }
    } else if (path === base + "/withheld/results.md") {
      [/^## (R\d+)/gm, /from (E\d+)/g].forEach(function (re) {
        while ((m = re.exec(text))) { var at = m.index + m[0].indexOf(m[1]); add(m[1], at, at + m[1].length); }
      });
    }
    return out;
  }

  // Where each item is cited, by dataset (README.md's examples left out): id -> [{path, start, listed}], in the
  // files' order. A dataset's files and its runs' files cite its items.
  // (computed for a dataset when first asked, again after more of its files are loaded)
  var REFS = {};
  function refsFor(ds) {
    if (REFS[ds]) return REFS[ds];
    var refs = REFS[ds] = {};
    Object.keys(files).forEach(function (p) {
      var f = files[p];
      if (f.kind !== "text" || f.stub || datasetOf(p) !== ds || /(^|\/)README\.md$/.test(p)) return;
      citations(p, f.text).forEach(function (c) { if (c.ref) (refs[c.id] = refs[c.id] || []).push({ path: p, start: c.start, listed: c.listed }); });
    });
    return refs;
  }
  function refsOf(id) { return (cur.ds ? refsFor(cur.ds) : {})[id] || []; }
  var ORDER_IN_EXP = ["summary.md", "findings.md", "plan.md", "review.md", "code.py", "output.txt"];
  function inExperiments(id) { return GRAPH ? refsOf(id).filter(function (r) { return r.path.indexOf(GRAPH + "/") === 0; }) : []; }
  // the summary's citations (not the description's list of every passage, which cites each once)
  function inContext(id) { return refsOf(id).filter(function (r) { return r.path === DESC && !r.listed; }); }
  function listed(id) { return refsOf(id).some(function (r) { return r.path === DESC && r.listed; }); }
  // pink: the run in view's experiments cite it; green: the description's summary does; grey: neither
  function tone(id) { return !cards[id] ? "missing" : uses[id] ? "pink" : cited[id] ? "green" : "grey"; }

  // ---------------------------------------------------------------- where we are
  function here() {
    var m = /^#\/([^?]*)(?:\?(.*))?$/.exec(location.hash) || [];
    var q = {};
    (m[2] || "").split("&").forEach(function (kv) { var p = kv.split("="); if (p[0]) q[p[0]] = decodeURIComponent(p[1] || ""); });
    var path = decodeURIComponent(m[1] || "");
    if (!files[path]) path = moved(path);
    return { path: files[path] ? path : START, id: q.cite || q.id, exp: q.exp };
  }
  function link(path, q) {
    var s = Object.keys(q || {}).filter(function (k) { return q[k] != null; }).map(function (k) { return k + "=" + encodeURIComponent(q[k]); }).join("&");
    return "#/" + path.split("/").map(encodeURIComponent).join("/") + (s ? "?" + s : "");
  }
  function go(path, q) { location.hash = link(path, q); }
  // A citation chosen: its file, at it; from that file, its place in the PDF.
  function follow(id) {
    var c = cards[id];
    if (!c) return;
    if (here().path === c.file && c.pdf && files[c.pdf]) go(c.pdf, { cite: id });
    else go(c.file, { cite: id });
  }
  // An experiment's citation of an item: the experiment's file that cites it, at the citation.
  function openInExperiment(n, id) {
    if (!GRAPH) return;
    var r = inExperiments(id).filter(function (x) { return x.path.indexOf(GRAPH + "/" + n + "/") === 0; });
    r.sort(function (a, b) { return ORDER_IN_EXP.indexOf(a.path.split("/").pop()) - ORDER_IN_EXP.indexOf(b.path.split("/").pop()); });
    if (inExperiments(id).length > 1 && search(id, "experiments")) return;   // cited more than once: the list of them
    if (r[0]) go(r[0].path, { cite: id });
    else go(GRAPH + "/" + n + "/summary.md");
  }
  // An item cited in more than one place: every place, as the editor's own list of references (what Shift+F12
  // opens), only those of the scope asked for ("context": the summary's sentences; "experiments": the run's
  // experiments' files). The list opens at the first of them; choosing one goes there. False if there are not two.
  var scope = null;
  function scoped(id) { return scope === "context" ? inContext(id) : scope === "experiments" ? inExperiments(id) : refsOf(id); }
  function search(id, where) {
    scope = where;
    var list = scoped(id), first = list[0];
    if (list.length < 2) { scope = null; return false; }
    VIEW[kindOf(files[first.path])] = "source";   // the list is the editor's: the source is shown
    afterShow = function () {
      var c = modelOf(first.path).cites.filter(function (x) { return x.ref && x.id === id && !x.listed; })[0];
      editor.setPosition(c.range.getStartPosition());
      editor.revealRangeInCenter(c.range);
      editor.focus();
      editor.trigger("page", "editor.action.referenceSearch.trigger", null);
    };
    if (here().path === first.path) show(); else go(first.path);
    return true;
  }
  // Where the summary cites an item; else its line in the description's list of every passage; else its own file.
  function openInContext(id) {
    if (search(id, "context")) return;
    if (inContext(id).length || listed(id)) go(DESC, { cite: id });
    else if (cards[id]) go(cards[id].file, { cite: id });
  }

  // ---------------------------------------------------------------- the explorer
  var OPEN = { runs: 1, data: 1 };   // (and the home run and its dataset's context, once known)
  // reading order: what the agents had, then the runs; in a run its graph first; in context/, the context first
  var ORDER = { "": ["data", "runs"] }, RUN_ORDER = ["experiments", "intent.md", "settings.json", "llm_usage_summary.json"];
  var DATA_ORDER = ["context", "source", "lib", "withheld", "usage.json"];
  var CTX_ORDER = ["context.md", "metadata.json", "evidence.json", "snippets.json", "README.md", "snippets"];
  var WH_ORDER = ["results.json", "evidence.json", "papers.json", "snippets.json", "results.md"];
  var FIRST = { "summary.md": 0, "findings.md": 1, "plan.md": 3, "code.py": 4, "output.txt": 5, "review.md": 6 };
  function orderOf(path) {
    if (path in ORDER) return ORDER[path];
    if (/^runs\/[^/]+$/.test(path)) return RUN_ORDER;
    if (/^data\/[^/]+$/.test(path)) return DATA_ORDER;
    if (/^data\/[^/]+\/context$/.test(path)) return CTX_ORDER;
    if (/^data\/[^/]+\/withheld$/.test(path)) return WH_ORDER;
    return null;
  }
  // a run's graph (its experiments folder) and an experiment's folder: [slug, n]
  function expFolder(path) { var m = /^runs\/([^/]+)\/experiments\/(\d+)$/.exec(path); return m && files["runs/" + m[1] + "/experiments"] ? [m[1], m[2]] : null; }
  function buildTree() {
    var root = { children: {} };
    document.querySelectorAll("#tree li[aria-expanded]").forEach(function (li) { OPEN[li.getAttribute("data-path")] = li.getAttribute("aria-expanded") === "true" ? 1 : 0; });
    $("tree").textContent = "";
    shownRow = null;
    Object.keys(files).sort().map(function (p) { return files[p]; }).forEach(function (f) {
      var parts = f.path.split("/"), n = root;
      parts.forEach(function (p, i) { n = n.children[p] = n.children[p] || { name: p, path: parts.slice(0, i + 1).join("/"), children: {} }; });
      n.file = f.kind;
    });
    // Runs with a page of their own (beside an older run): each a folder like this run's, its page behind it. Chosen,
    // it opens that page (on its graph); opened by its caret or Right, it lists what it has at its top, each row
    // opening that page there. A run whose dataset has changed since it used it: listed in `runs`, not in the tree.
    Object.keys(RUNS).map(function (k) { return RUNS[k]; }).forEach(function (r) {
      if (!r.href) return;
      var base = "runs/" + r.slug, kids = {};
      (r.has || []).forEach(function (k) { kids[k] = { name: k, path: base + "/" + k, children: {}, href: runHref(r.slug, k) }; });
      root.children.runs.children[r.slug] = { name: r.slug, path: base, children: kids, href: runHref(r.slug, r.has && r.has.indexOf("experiments") >= 0 ? "experiments" : "") };
    });
    function build(n, ul, level) {
      Object.keys(n.children).sort(function (a, b) {
        var A = n.children[a], B = n.children[b], O = orderOf(n.path || "");
        if (n.path === "runs" || n.path === "data") return a.localeCompare(b, undefined, { numeric: true });
        if (O) return (O.indexOf(a) + 1 || 99) - (O.indexOf(b) + 1 || 99) || /\.json\.gz$/.test(a) - /\.json\.gz$/.test(b) || a.localeCompare(b);   // (an OCR record last)
        if (!A.file !== !B.file) return A.file ? 1 : -1;
        var x = a in FIRST ? FIRST[a] : /^figure-/.test(a) ? 2 : 50, y = b in FIRST ? FIRST[b] : /^figure-/.test(b) ? 2 : 50;
        return x - y || a.localeCompare(b, undefined, { numeric: true });
      }).forEach(function (k) {
        var c = n.children[k], li = el("li", { role: "treeitem", "aria-level": level, tabindex: "-1", "data-path": c.path }), row = el("div", { class: "row" });
        row.appendChild(el("span", { class: "twisty" }, ""));
        row.appendChild(el("span", { class: "name" }, k));
        row.style.paddingLeft = (12 + (level - 1) * 14) + "px";
        li.appendChild(row);
        var folder = Object.keys(c.children).length > 0, exp = expFolder(c.path), graph = /^runs\/[^/]+$/.test(c.path) && files[c.path + "/experiments"];
        // the app's own icons, at the row's right: the graph on `experiments`, an experiment on each of its folders
        if (c.file === "frame") row.appendChild(icon(ICONS.graph, "graph"));
        else if (exp) row.appendChild(icon(ICONS.experiment, "experiment"));
        if (c.file) li.setAttribute("aria-selected", "false");
        if (c.href && !folder) row.onclick = function () { location.href = c.href; };
        else if (!folder) {
          row.onclick = function () { go(c.path); };
          row.ondblclick = function () { pin(c.path); };
        } else {
          li.setAttribute("aria-expanded", OPEN[c.path] ? "true" : "false");
          row.firstChild.textContent = OPEN[c.path] ? "▾" : "▸";
          // A folder opens and closes. `experiments` is also the graph, and an experiment's folder its panel in the
          // graph: chosen, the view is shown and the folder opened; chosen again, the folder closes or opens.
          row.firstChild.onclick = function (ev) { ev.stopPropagation(); toggle(li); };   // the caret alone: open or closed
          row.onclick = c.href ? function () { location.href = c.href; } : c.file === "frame" || c.file === "runs" ? function () {
            var at = here();
            if (at.path === c.path && !at.exp) return toggle(li);
            toggle(li, true);
            go(c.path);
          } : graph ? function () {   // a run: its graph
            if (li.getAttribute("aria-expanded") === "true" && here().path === c.path + "/experiments") return toggle(li);
            toggle(li, true);
            go(c.path + "/experiments");
          } : exp ? function () {
            var at = here(), g = "runs/" + exp[0] + "/experiments";
            if (at.path === g && at.exp === exp[1]) return toggle(li);
            toggle(li, true);
            go(g, { exp: exp[1] });
          } : function () { toggle(li); };
          var sub = el("ul", { role: "group" });
          build(c, sub, level + 1);
          li.appendChild(sub);
        }
        ul.appendChild(li);
      });
    }
    build(root, $("tree"), 1);
    var first = document.querySelector("#tree li");
    if (first) first.tabIndex = 0;
  }
  // Two of the icons AutoDiscovery's app uses (MUI's HubOutlined, its run icon, and ScienceOutlined, its experiments
  // icon; @mui/icons-material 5, Apache-2.0), as their paths: the report viewer's build leaves them out.
  var ICONS = {
    graph: "M21 6.5c-1.66 0-3 1.34-3 3 0 .07 0 .14.01.21l-2.03.68c-.64-1.21-1.82-2.09-3.22-2.32V5.91C14.04 5.57 15 4.4 15 3c0-1.66-1.34-3-3-3S9 1.34 9 3c0 1.4.96 2.57 2.25 2.91v2.16c-1.4.23-2.58 1.11-3.22 2.32l-2.04-.68C6 9.64 6 9.57 6 9.5c0-1.66-1.34-3-3-3s-3 1.34-3 3 1.34 3 3 3c1.06 0 1.98-.55 2.52-1.37l2.03.68c-.2 1.29.17 2.66 1.09 3.69l-1.41 1.77C6.85 17.09 6.44 17 6 17c-1.66 0-3 1.34-3 3s1.34 3 3 3 3-1.34 3-3c0-.68-.22-1.3-.6-1.8l1.41-1.77c1.36.76 3.02.75 4.37 0l1.41 1.77c-.37.5-.59 1.12-.59 1.8 0 1.66 1.34 3 3 3s3-1.34 3-3-1.34-3-3-3c-.44 0-.85.09-1.23.26l-1.41-1.77c.93-1.04 1.29-2.4 1.09-3.69l2.03-.68c.53.82 1.46 1.37 2.52 1.37 1.66 0 3-1.34 3-3S22.66 6.5 21 6.5m-18 4c-.55 0-1-.45-1-1s.45-1 1-1 1 .45 1 1-.45 1-1 1M6 21c-.55 0-1-.45-1-1s.45-1 1-1 1 .45 1 1-.45 1-1 1m5-18c0-.55.45-1 1-1s1 .45 1 1-.45 1-1 1-1-.45-1-1m1 12c-1.38 0-2.5-1.12-2.5-2.5S10.62 10 12 10s2.5 1.12 2.5 2.5S13.38 15 12 15m6 4c.55 0 1 .45 1 1s-.45 1-1 1-1-.45-1-1 .45-1 1-1m3-8.5c-.55 0-1-.45-1-1s.45-1 1-1 1 .45 1 1-.45 1-1 1",
    experiment: "M13 11.33 18 18H6l5-6.67V6h2m2.96-2H8.04c-.42 0-.65.48-.39.81L9 6.5v4.17L3.2 18.4c-.49.66-.02 1.6.8 1.6h16c.82 0 1.29-.94.8-1.6L15 10.67V6.5l1.35-1.69c.26-.33.03-.81-.39-.81"
  };
  function icon(d, name) {   // the row's text does not say what the icon does, so the icon is named
    var NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), path = svg.appendChild(document.createElementNS(NS, "path"));
    svg.setAttribute("class", "icon");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", name);
    path.setAttribute("d", d);
    return svg;
  }
  function runHref(slug, rest) { return "../" + encodeURIComponent(slug) + "/index.html#/runs/" + encodeURIComponent(slug) + (rest ? "/" + rest : ""); }
  function toggle(li, force) {
    var on = force != null ? force : li.getAttribute("aria-expanded") !== "true";
    li.setAttribute("aria-expanded", String(on));
    li.firstChild.firstChild.textContent = on ? "▾" : "▸";
  }
  function visible() { return [].filter.call(document.querySelectorAll("#tree li"), function (li) { return li.offsetParent !== null; }); }
  function focusItem(li) { document.querySelectorAll("#tree li[tabindex='0']").forEach(function (x) { x.tabIndex = -1; }); li.tabIndex = 0; li.focus(); }
  $("tree").addEventListener("keydown", function (e) {
    var li = e.target.closest("li");
    if (!li) return;
    var vis = visible(), i = vis.indexOf(li), folder = li.hasAttribute("aria-expanded");
    if (e.key === "ArrowDown" && vis[i + 1]) focusItem(vis[i + 1]);
    else if (e.key === "ArrowUp" && vis[i - 1]) focusItem(vis[i - 1]);
    else if (e.key === "ArrowRight" && folder) { if (li.getAttribute("aria-expanded") !== "true") toggle(li, true); else if (vis[i + 1]) focusItem(vis[i + 1]); }
    else if (e.key === "ArrowLeft") { if (folder && li.getAttribute("aria-expanded") === "true") toggle(li, false); else { var p = li.parentElement.closest("li"); if (p) focusItem(p); } }
    else if (e.key === "Home") focusItem(vis[0]);
    else if (e.key === "End") focusItem(vis[vis.length - 1]);
    else if (e.key === "Enter" || e.key === " ") li.firstChild.onclick();   // as a click
    else return;
    e.preventDefault();
  });
  function treeItem(path) { return document.querySelector('#tree li[data-path="' + path.replace(/"/g, "") + '"]'); }
  // The row in view in the explorer, scrolling nothing else; and the one Tab reaches.
  function showRow(li) {
    var tree = $("explorer"), r = li.firstChild.getBoundingClientRect(), t = tree.getBoundingClientRect();
    if (r.top < t.top) tree.scrollTop -= t.top - r.top;
    else if (r.bottom > t.bottom) tree.scrollTop += r.bottom - t.bottom;
    document.querySelectorAll("#tree li[tabindex='0']").forEach(function (x) { x.tabIndex = -1; });
    li.tabIndex = 0;
  }
  // An item newly shown: its folders opened (and an experiment's own folder, its panel being in the graph) and its
  // row in view. Shown again (Back, a tab, a citation in the same file), folders closed since stay closed.
  var shownRow = null;
  function reveal(li, self) {
    if (!li || shownRow === li) return;
    shownRow = li;
    for (var p = self ? li : li.parentElement.closest("li"); p; p = p.parentElement.closest("li")) toggle(p, true);
    showRow(li);
  }
  // An experiment's folder: marked (its panel is in the graph).
  function revealFolder(path) {
    var li = treeItem(path);
    if (!li) return;
    document.querySelectorAll("#tree li.is-current").forEach(function (x) { x.classList.remove("is-current"); });
    li.classList.add("is-current");
    reveal(li, true);
  }
  function selectInTree(path) {
    document.querySelectorAll("#tree li.is-current").forEach(function (x) { x.classList.remove("is-current"); });
    document.querySelectorAll("#tree li[aria-selected='true']").forEach(function (x) { x.setAttribute("aria-selected", "false"); });
    var li = treeItem(path);
    if (!li) return;
    li.setAttribute("aria-selected", "true");
    reveal(li);
  }

  // ---------------------------------------------------------------- tabs
  var tabs = [], active = null;   // {path, hash, preview}
  function openTab(path) {
    var t = tabs.filter(function (x) { return x.path === path; })[0];
    if (!t) {
      t = { path: path, preview: tabs.length > 0 };   // the first file opened stays
      var i = tabs.map(function (x) { return x.preview; }).indexOf(true);
      if (i >= 0) tabs[i] = t; else tabs.push(t);
    }
    t.hash = location.hash || link(path);
    active = path;
    renderTabs();
  }
  function pin(path) {
    tabs.forEach(function (t) { if (t.path === path) t.preview = false; });
    renderTabs();
  }
  function closeTab(path) {
    var i = tabs.map(function (t) { return t.path; }).indexOf(path);
    if (i < 0) return;
    tabs.splice(i, 1);
    if (path !== active) return renderTabs();
    var next = tabs[Math.min(i, tabs.length - 1)];
    if (next) return void (location.hash = next.hash);
    active = null;   // nothing open
    renderTabs();
    $("editor").hidden = $("pane").hidden = true;
    for (var k in frames) frames[k].hidden = true;
    $("view").removeAttribute("aria-labelledby");
    selectInTree("");
  }
  // a tab's name: its file and the folder it is in (a run's graph: the run and `experiments`)
  function tabName(path) { return path.split("/").slice(-2).join("/"); }
  function renderTabs() {
    var bar = $("tabs");
    bar.textContent = "";
    tabs.forEach(function (t, i) {
      var on = t.path === active;
      var tab = el("div", { class: "tab" + (t.preview ? " preview" : ""), role: "tab", id: "tab-" + i, "aria-controls": "view", "aria-selected": String(on), tabindex: on ? "0" : "-1", title: t.path });
      if (on) $("view").setAttribute("aria-labelledby", "tab-" + i);
      var x = el("button", { class: "x", "aria-label": "Close " + t.path, tabindex: "-1" }, "×");
      tab.appendChild(el("span", { class: "name" }, tabName(t.path)));
      tab.appendChild(x);
      tab.onclick = function () { location.hash = t.hash; };
      tab.ondblclick = function () { pin(t.path); };
      tab.onauxclick = function (ev) { if (ev.button === 1) closeTab(t.path); };
      tab.onkeydown = function (ev) {
        // Left and Right move along the tabs, Delete closes one (the keyboard stays on the tabs); Enter keeps a
        // preview tab and goes into its view.
        if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") location.hash = tabs[(i + (ev.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length].hash;
        else if (ev.key === "Delete") closeTab(t.path);
        else if (ev.key === "Enter") {
          var f = files[t.path];
          pin(t.path);
          var fr = f.kind === "frame" ? frames["graph:" + runOf(t.path)] : f.kind === "pdf" ? frames["pdf:" + datasetOf(t.path)] : null;
          return void (f.kind === "text" && editor ? editor : fr || $("view")).focus();
        } else return;
        setTimeout(function () { var cur_ = document.querySelector("#tabs [aria-selected=true]"); if (cur_) cur_.focus(); }, 0);
      };
      x.onclick = function (ev) { ev.stopPropagation(); closeTab(t.path); };
      bar.appendChild(tab);
    });
    var on = bar.querySelector("[aria-selected=true]");
    if (on) on.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  // ---------------------------------------------------------------- loading a library
  var loading = {};
  function script(src) {
    return loading[src] || (loading[src] = new Promise(function (ok, fail) {
      var s = el("script", { src: src });
      s.onload = ok;
      s.onerror = function () { fail(new Error("could not load " + src)); };
      document.head.appendChild(s);
    }));
  }

  // ---------------------------------------------------------------- text, in Monaco
  var editor = null, models = {}, monacoReady = null, M = null, modelOf = function () { return null; };
  // A model's citations in their colours, for the run in view: drawn again when the run changes.
  function colour(model) {
    var key = cur.run + "|" + cur.ds;
    if (model.toneKey === key) return;
    model.toneKey = key;
    model.toneIds = model.deltaDecorations(model.toneIds || [], model.cites.map(function (c) {
      var t = tone(c.id);
      return { range: c.range, options: { inlineClassName: "cite-" + t,
        overviewRuler: { color: t === "pink" ? "#f0529c" : "#0fcb8c", position: M.editor.OverviewRulerLane.Right } } };
    }));
  }
  function loadMonaco() {
    if (monacoReady) return monacoReady;
    var vs = new URL(D.libs.monaco, location.href).href;
    window.MonacoEnvironment = { getWorker: function () {   // from disk Monaco runs its workers' code in the page
      if (/^file:/.test(vs)) throw new Error("no web workers from file://");
      return new Worker("data:text/javascript;charset=utf-8," + encodeURIComponent(
        "self.MonacoEnvironment={baseUrl:'" + vs.replace(/vs$/, "") + "'};importScripts('" + vs + "/base/worker/workerMain.js');"));
    } };
    monacoReady = script(vs + "/loader.js").then(function () {
      return new Promise(function (ok, fail) { window.require.config({ paths: { vs: vs } }); window.require(["vs/editor/editor.main"], ok, fail); });
    }).then(function () {
      M = window.monaco;
      M.languages.setMonarchTokensProvider("json", { tokenizer: { root: [
        [/"(?:[^"\\]|\\.)*"(?=\s*:)/, "type"], [/"(?:[^"\\]|\\.)*"/, "string"],
        [/-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?/, "number"], [/\b(?:true|false|null)\b/, "keyword"], [/[{}\[\],:]/, "delimiter"]] } });
      M.editor.defineTheme("varnish", { base: "vs-dark", inherit: true,
        // code in the viewer's own colours for code (its highlighter's theme, hljs "monokai": keywords #f92672,
        // strings and names #a6e22e, attributes #bf79db, comments #75715e), three of them lightened just enough to be
        // 4.5:1 on this ground everywhere (#fc83af, #cd96e3, #acaa9e); a JSON key and a class in the viewer's head green
        rules: [{ token: "keyword", foreground: "fc83af", fontStyle: "bold" }, { token: "string", foreground: "a6e22e" },
                { token: "comment", foreground: "acaa9e", fontStyle: "italic" }, { token: "number", foreground: "faf2e9" },
                { token: "type", foreground: "9fead1" }, { token: "tag", foreground: "cd96e3" }, { token: "attribute", foreground: "cd96e3" },
                { token: "annotation", foreground: "cd96e3" }, { token: "regexp", foreground: "cd96e3" }, { token: "string.escape", foreground: "cd96e3" },
                { token: "predefined", foreground: "a6e22e" }, { token: "operator", foreground: "faf2e9" }, { token: "delimiter", foreground: "faf2e9" },
                { token: "strong", fontStyle: "bold" }, { token: "emphasis", fontStyle: "italic" }, { token: "keyword.md", foreground: "0fcb8c", fontStyle: "bold" },
                { token: "string.key.json", foreground: "9fead1" }, { token: "string.value.json", foreground: "a6e22e" }, { token: "keyword.json", foreground: "fc83af" },
                // (a "<5" in prose is no tag: what Markdown takes for HTML stays in the text's colour)
                { token: "tag.md", foreground: "faf2e9" }, { token: "tag.html", foreground: "faf2e9" }, { token: "attribute.name", foreground: "faf2e9" },
                { token: "attribute.value", foreground: "faf2e9" }, { token: "delimiter.html", foreground: "faf2e9" }, { token: "string.html", foreground: "faf2e9" },
                { token: "string.link.md", foreground: "9fead1" }, { token: "variable.md", foreground: "cd96e3" }],
        // no ground of its own: the page's shows through, as behind the graph
        colors: { "editor.background": "#00000000", "editorGutter.background": "#00000000", "editor.foreground": "#faf2e9", "editorLineNumber.foreground": "#faf2e999",
          "editorLineNumber.activeForeground": "#faf2e9", "editor.lineHighlightBackground": "#faf2e90a", "editor.lineHighlightBorder": "#00000000",
          "editorOverviewRuler.border": "#00000000",
          "peekViewEditor.background": "#0a3235", "peekViewResult.background": "#062e31", "peekView.border": "#0fcb8c",
          "peekViewTitle.background": "#0a3235", "editorLink.activeForeground": "#0fcb8c",
          "editor.selectionBackground": "#105257", "textLink.foreground": "#0fcb8c", "textLink.activeForeground": "#6fe0ba", "scrollbarSlider.background": "#10525788" } });
      M.editor.setTheme("varnish");
      // Python in a grammar of the page's own (python-tokens.json, given as D.python): Monaco's own loses its place
      // at an f-string's {...} and colours everything after it as a string. Strings with their prefixes (f, r, b, u
      // and their pairs) in each quote, single or triple; an f-string's {...} as code, nested quotes and brackets
      // in it, doubled braces as escapes.
      if (D.python) {
        var tok = {};
        Object.keys(D.python.tokenizer).forEach(function (st) { tok[st] = D.python.tokenizer[st].map(function (r) { return [new RegExp(r[0]), r[1]]; }); });
        M.languages.register({ id: "py" });
        M.languages.setMonarchTokensProvider("py", { defaultToken: D.python.defaultToken, keywords: D.python.keywords, tokenizer: tok });
      }
      modelOf = function (path) {
        var f = files[path];
        if (models[path] || !f || f.kind !== "text" || f.stub) return models[path] || null;
        var model = M.editor.createModel(f.text, f.lang === "python" && D.python ? "py" : f.lang, M.Uri.parse("file:///" + f.path));
        model.updateOptions({ bracketColorizationOptions: { enabled: false, independentColorPoolPerBracketType: false } });   // brackets in the text's colour
        model.cites = citations(f.path, f.text).map(function (c) {
          var a = model.getPositionAt(c.start), b = model.getPositionAt(c.end);
          var id = model.getPositionAt(c.start + (c.named || 0));
          return { id: c.id, ref: c.ref, listed: c.listed, range: new M.Range(a.lineNumber, a.column, b.lineNumber, b.column),
            path: c.named ? new M.Range(a.lineNumber, a.column, id.lineNumber, id.column) : null };
        });
        // a citation reads [E128]: the file an older one names before the ID is in the text, not on the screen
        model.deltaDecorations([], model.cites.filter(function (c) { return c.path; }).map(function (c) { return { range: c.path, options: { inlineClassName: "cite-path" } }; }));
        return (models[f.path] = model);
      };
      function citeAt(model, pos) {
        return (model.cites || []).filter(function (c) { return c.range.containsPosition(pos); })[0];
      }
      function where(id) {   // id -> [{uri, range}]: every citation of it in the dataset in view
        var out = [];
        Object.keys(files).forEach(function (p) {
          if (files[p].kind === "text" && !files[p].stub && datasetOf(p) === cur.ds && !/(^|\/)README\.md$/.test(p) && (!scope || scoped(id).some(function (r) { return r.path === p; })) && modelOf(p))
            models[p].cites.forEach(function (x) { if (x.ref && x.id === id && !(scope === "context" && x.listed)) out.push({ uri: models[p].uri, range: x.range }); });
        });
        return out;
      }
      M.languages.registerReferenceProvider("*", { provideReferences: function (model, pos) {
        var c = citeAt(model, pos);
        return c ? where(c.id) : [];
      } });
      M.editor.registerEditorOpener({ openCodeEditor: function (_source, uri, sel) {   // F12, or a reference chosen in the peek list
        var path = uri.path.replace(/^\//, ""), line = sel && (sel.startLineNumber || sel.lineNumber);
        if (!files[path]) return false;
        if (line) afterShow = function () {   // there, and what was chosen flashed as any followed link
          var at = { lineNumber: line, column: sel.startColumn || sel.column || 1 }, c = citeAt(editor.getModel(), at);
          editor.revealLineInCenter(line);
          editor.setPosition(at);
          if (c) revealed = editor.getModel().deltaDecorations(revealed, [{ range: c.range, options: { inlineClassName: "reveal" } }]);
        };
        if (here().path === path && afterShow) { afterShow(); afterShow = null; } else go(path);
        return true;
      } });
      editor = M.editor.create($("editor"), { model: null, theme: "varnish", readOnly: true, domReadOnly: true, wordWrap: "on", minimap: { enabled: false },
        automaticLayout: true, scrollBeyondLastLine: false, renderLineHighlight: "line", links: false, hover: { enabled: false },
        matchBrackets: "never", guides: { indentation: false },
        fontSize: 13, lineHeight: 21, fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace", lineNumbers: narrow.matches ? "off" : "on",
        accessibilitySupport: "auto", padding: { top: 16 },
        occurrencesHighlight: "off", stickyScroll: { enabled: false }, unicodeHighlight: { ambiguousCharacters: false, invisibleCharacters: false },
        // a sideways two-finger swipe is the browser's Back or Forward: the editor (wrapped, nothing to scroll sideways) leaves it alone
        scrollbar: { alwaysConsumeMouseWheel: false, horizontal: "hidden" } });
      narrow.addEventListener("change", function () { if (!editor.getModel() || editor.getModel().getLanguageId() !== "markdown") editor.updateOptions({ lineNumbers: narrow.matches ? "off" : "on" }); });
      // A click on a citation opens the file it names (a selection is left alone).
      editor.onMouseUp(function (ev) {
        var sel = editor.getSelection();
        if (!ev.target.position || (sel && !sel.isEmpty()) || ev.event.rightButton) return;
        var c = citeAt(editor.getModel(), ev.target.position);
        if (c) follow(c.id);
      });
      // Its card: under the pointer after a moment; at the cursor on Ctrl+K Ctrl+I, with the keyboard in it. The card
      // is anchored to its citation: it moves as the text scrolls and closes once the citation leaves the view.
      var over = null;
      function rangeRect(range) {
        return function () {
          var a = editor.getScrolledVisiblePosition(range.getStartPosition()), b = editor.getScrolledVisiblePosition(range.getEndPosition()),
              box = editor.getDomNode().getBoundingClientRect(), info = editor.getLayoutInfo();
          if (!a || !b) return null;
          var r = { left: box.left + a.left, right: box.left + Math.max(a.left, b.left), top: box.top + a.top, bottom: box.top + b.top + b.height };
          return r.bottom < box.top || r.top > box.top + info.height ? null : r;
        };
      }
      editor.onMouseMove(function (ev) {
        var c = ev.target.type === M.editor.MouseTargetType.CONTENT_TEXT && ev.target.position && citeAt(editor.getModel(), ev.target.position);
        if (!c) { if (over) { over = null; leaveCard(); } return; }
        if (over === c) return;
        over = c;
        clearTimeout(popTimer);
        popTimer = setTimeout(function () { showCard(c.id, rangeRect(c.range)); }, 250);
      });
      editor.onMouseLeave(function () { over = null; leaveCard(); });
      editor.onDidScrollChange(function () { anchorCard(); });
      function atCursor() { return citeAt(editor.getModel(), editor.getPosition()); }
      editor.addAction({ id: "page.refs", label: "List where the citation at the cursor is cited", keybindings: [M.KeyMod.Shift | M.KeyCode.F12],
        run: function () { scope = null; editor.trigger("page", "editor.action.referenceSearch.trigger", null); } });   // (everywhere, not a card's scope)
      editor.addAction({ id: "page.follow", label: "Open the citation at the cursor", keybindings: [M.KeyCode.Enter, M.KeyCode.F12],
        run: function () { var c = atCursor(); if (c) follow(c.id); } });
      editor.addAction({ id: "page.card", label: "Show the card of the citation at the cursor",
        keybindings: [M.KeyMod.chord(M.KeyMod.CtrlCmd | M.KeyCode.KeyK, M.KeyMod.CtrlCmd | M.KeyCode.KeyI)],
        run: function () {
          var c = atCursor();
          if (c && rangeRect(c.range)()) showCard(c.id, rangeRect(c.range), function () { editor.focus(); });
        } });
    });
    return monacoReady;
  }
  // The line an item is defined on, in its file.
  function defined(id) {
    var c = cards[id];
    return c.kind === "measurement" ? "- " + id + ": " : /results\.md$/.test(c.file) ? "## " + id : /evidence\.json$/.test(c.file) ? '"uuid": "' + id + '"' : '"id": "' + id + '"';
  }
  var revealed = [], views = {}, afterShow = null;
  function showText(f, at) {
    $("pane").hidden = true;
    $("editor").hidden = false;
    loadMonaco().then(function () {
      if (here().path !== f.path) return;
      var model = modelOf(f.path), old = editor.getModel();
      if (old) views[old.uri.path] = editor.saveViewState();
      colour(model);
      editor.updateOptions(f.lang === "markdown"   // prose in Manrope; code in a monospace font, with line numbers
        ? { fontFamily: "Manrope, Arial, sans-serif", fontSize: 16, lineHeight: 26, lineNumbers: "off", padding: { top: narrow.matches ? 56 : 24 }, wordWrap: "bounded", wordWrapColumn: 96, wrappingStrategy: "advanced" }   // wrapped as the browser measures it
        : { fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace", fontSize: 13, lineHeight: 21, lineNumbers: narrow.matches ? "off" : "on", padding: { top: 16 }, wordWrap: "on", wrappingStrategy: "simple" });
      editor.setModel(model);
      editor.updateOptions({ ariaLabel: f.path + ", read-only. On a citation: Enter opens its file, Ctrl+K Ctrl+I shows its card, Shift+F12 lists where it is cited." });
      revealed = model.deltaDecorations(revealed, []);
      var card = at.id && cards[at.id], hit = null;
      if (card && card.file === f.path) hit = model.findMatches(defined(at.id), false, false, true, null, false)[0];
      else if (at.id) hit = model.cites.filter(function (c) { return c.id === at.id && c.ref; })[0];   // where this file cites it
      if (hit) {
        editor.revealRangeInCenter(hit.range);
        editor.setPosition(hit.range.getStartPosition());
        revealed = model.deltaDecorations([], [{ range: hit.range, options: { inlineClassName: "reveal" } }]);
      } else if (views[model.uri.path]) editor.restoreViewState(views[model.uri.path]);
      else editor.revealLine(1);
      if (!coarse) editor.focus();
      if (afterShow) { var then = afterShow; afterShow = null; setTimeout(then, 0); }
    }, function () {   // no Monaco: the text, plain
      $("editor").hidden = true;
      var pane = $("pane");
      pane.hidden = false;
      pane.textContent = "";
      var pad = el("div", { class: "pad" });
      pad.appendChild(el("p", { class: "sub" }, "The editor could not be loaded; this is the file as plain text."));
      pad.appendChild(el("pre", { style: "white-space:pre-wrap;font:12px/1.5 ui-monospace,Menlo,monospace" }, f.text));
      pane.appendChild(pad);
    });
  }

  // ---------------------------------------------------------------- frames: a graph per run, a reader per dataset
  var frames = {};
  function frame(key, title, make) {
    if (!frames[key]) {
      frames[key] = el("iframe", { title: title, class: "frame" });
      make(frames[key]);
      $("view").appendChild(frames[key]);
    }
    frames[key].hidden = false;
    return frames[key];
  }
  function frameOf(win) { for (var k in frames) if (frames[k].contentWindow === win) return k; return null; }

  // The PDF reader: the prototype's (reader/: card-page.js, cardview.js, card.css, card.html's body), unchanged
  // but for its data (cardview.js is the page's own script #cardview, run again in the frame). Each dataset has its
  // own reader in a frame of its own (?embed=1&view=pdf), named by the dataset: its data, the passages as the card of
  // a data bundle and each PDF's bytes, it reads from this page; where each passage's lines are on its page it finds
  // from the PDF's text layer as the page is drawn (DATACARD_PLACE), inside the passage's boxes. It says when it is
  // ready ({type: "datacard:ready"}), shows a document or an item ({type: "datacard:show", id, open, source}), is
  // told which of the run's experiments cite what ({type: "datacard:uses"}, again whenever the run in view changes)
  // and asks for an experiment's or the context's citation of an item ({type: "datacard:exp", exp, id},
  // {type: "datacard:ctx", id}).
  function readerData() {   // runs in the reader's frame, before its code
    var R = window.parent.__readers[window.name];
    window.DATACARD_PARAMS = "embed=1&view=pdf";
    window.AUTODISCOVERY_CARDS = [R.card];
    window.DATACARD_PDFS = R.pdfs;
    window.DATACARD_USES = R.uses;
    window.DATACARD_RUN = R.run;
    // Where a quote sits on its page, from the PDF's own text layer: one box per printed line, as page fractions
    // [x0, y0, x1, y1] from the top left. Only the text inside the quote's boxes (`block`, their union, the same
    // fractions) is searched. Quote and page are compared with spaces and hyphens dropped, so a word broken across
    // lines matches; a quote is matched piece by piece around its removed sentences and the OCR's $math$: the longest
    // piece first, then the pieces before it backwards from it and those after it forwards, so a short piece is
    // not taken for an earlier use of the same word. One the OCR read a little differently is matched by its first
    // and last 30 letters. Null where it cannot be placed (no text layer, a table): the quote keeps its boxes.
    // (l, I, | and 1 are read as one letter, and O as 0: a print's "lOO%" is the OCR's "100%")
    var key = function (s) { return s.normalize("NFKC").replace(/[\s\-­‐‑]/g, "").toLowerCase().replace(/[il|]/g, "1").replace(/o/g, "0"); };
    function itemBox(it, view, a, b, len) {   // the part of a text item from letter a to letter b, as page fractions
      var tr = it.transform, h = it.height || Math.abs(tr[3]);
      var r = view.convertToViewportRectangle([tr[4] + it.width * a / len, tr[5] - h * 0.2, tr[4] + it.width * b / len, tr[5] + h]);
      return [Math.min(r[0], r[2]) / view.width, Math.min(r[1], r[3]) / view.height, Math.max(r[0], r[2]) / view.width, Math.max(r[1], r[3]) / view.height];
    }
    function lineBoxes(tc, view, text, block) {
      var keys = "", owner = [], spans = [], M_ = 0.01;
      tc.items.forEach(function (it, i) {
        var k = key(it.str || "");
        if (!k) return;
        if (block) {   // the item's middle inside the block, give or take 1% of the page
          var b = itemBox(it, view, 0, k.length, k.length), x = (b[0] + b[2]) / 2, y = (b[1] + b[3]) / 2;
          if (x < block[0] - M_ || x > block[2] + M_ || y < block[1] - M_ || y > block[3] + M_) return;
        }
        keys += k;
        for (var j = 0; j < k.length; j++) owner.push(i);
      });
      var pieces = text.split(/\[removed: result statement\]|\$[^$]*\$/).map(key).filter(function (k) { return k.length > 3; });
      if (!pieces.length) return null;
      var top = 0;
      pieces.forEach(function (p, i) { if (p.length > pieces[top].length) top = i; });
      var at = keys.indexOf(pieces[top]);
      if (at < 0) spans = null;
      else {
        spans[top] = [at, at + pieces[top].length];
        // a piece the page prints a little differently is left out, and the rest still placed: most of a quote's
        // lines marked is better than its block marked by one line
        var from = spans[top][0], to = spans[top][1];
        for (var p = top - 1; p >= 0; p--) {
          var x = from - pieces[p].length, a = x < 0 ? -1 : keys.lastIndexOf(pieces[p], x);
          if (a >= 0) { spans[p] = [a, a + pieces[p].length]; from = a; }
        }
        for (p = top + 1; p < pieces.length; p++) {
          var z = keys.indexOf(pieces[p], to);
          if (z >= 0) { spans[p] = [z, z + pieces[p].length]; to = spans[p][1]; }
        }
        spans = spans.filter(Boolean);
      }
      if (!spans) {
        var k = pieces.join(""), head = k.slice(0, 30), tail = k.slice(-30), a2 = keys.indexOf(head), z2 = keys.lastIndexOf(tail);
        if (k.length < 90 || a2 < 0 || z2 < a2 || keys.indexOf(head, a2 + 1) >= 0 || keys.indexOf(tail) !== z2 || Math.abs(z2 + 30 - a2 - k.length) > 0.15 * k.length) return null;
        spans = [[a2, z2 + 30]];
      }
      var boxes = [];
      spans.forEach(function (s) {
        for (var c = s[0], n; c < s[1]; c += n) {   // each text item the span covers, cut to the part of it covered
          var i = owner[c], first = owner.indexOf(i), it = tc.items[i];
          for (n = 0; c + n < s[1] && owner[c + n] === i; n++);
          var b = itemBox(it, view, c - first, c - first + n, key(it.str).length);
          var last = boxes[boxes.length - 1];
          if (last && Math.min(last[3], b[3]) - Math.max(last[1], b[1]) > 0.5 * (b[3] - b[1])) {   // the same printed line
            last[0] = Math.min(last[0], b[0]); last[1] = Math.min(last[1], b[1]); last[2] = Math.max(last[2], b[2]); last[3] = Math.max(last[3], b[3]);
          } else boxes.push(b);
        }
      });
      return boxes.length ? boxes.map(function (b) { return b.map(function (v) { return Math.round(v * 1e5) / 1e5; }); }) : null;
    }
    function union(boxes) {
      var u = boxes[0].slice();
      boxes.forEach(function (b) { u[0] = Math.min(u[0], b[0]); u[1] = Math.min(u[1], b[1]); u[2] = Math.max(u[2], b[2]); u[3] = Math.max(u[3], b[3]); });
      return u;
    }
    var placed = {};
    window.DATACARD_PLACE = function (tc, view, source, n) {
      if (!tc || placed[source + "#" + n]) return;
      placed[source + "#" + n] = true;
      var on = [];
      Object.keys(R.card.cites).forEach(function (k) { var c = R.card.cites[k]; if (c.source === source && c.page === n && c.boxes && c.boxes.length) on.push(c); });
      R.card.results.forEach(function (f) { if (f.source === source && f.page === n && f.boxes && f.boxes.length) on.push(f); });
      var blocks = on.map(function (c) { return union(c.boxes); });   // where each one is (its OCR block, or its lines)
      on.forEach(function (c, i) {
        var lines = lineBoxes(tc, view, String(c.text || ""), blocks[i]);
        if (lines) c.boxes.splice.apply(c.boxes, [0, c.boxes.length].concat(lines));   // in place: the reader's findings share it
      });
    };
  }
  var readers = {};   // dataset -> {ready, pending}
  function toPdf(ds, msg) {
    var r = readers[ds] = readers[ds] || { ready: false, pending: [] };
    if (frames["pdf:" + ds] && r.ready) frames["pdf:" + ds].contentWindow.postMessage(msg, "*");
    else r.pending.push(msg);
  }
  // What a link was followed to in the reader: its outline flashes once in the viewer's pink (pink-100) and settles
  // to its own colour; with reduced motion there is no flash and it stays pink (the reader's own style, added to)
  var CHOSEN = "@keyframes followed{from{border-color:#f0529c;box-shadow:0 0 0 6px #f0529c}}@keyframes followed-text{from{background:rgba(240,82,156,.9)}}" +
    ".bxcur.flash{animation:followed .9s ease-out 1}.pdf-only .ut mark.flash{animation:followed-text .9s ease-out 1}" +
    "@media (prefers-reduced-motion:reduce){.bxcur.followed{border-color:#f0529c}.pdf-only .ut mark.followed{border-bottom-color:#f0529c}}";
  function tag(attrs, body) { return "<" + "script" + attrs + ">" + body + "</" + "script>"; }   // (this page's own code holds no script tag)
  function readerUses(ds) { return ds === cur.ds ? uses : {}; }
  // the run whose experiments are pink (the cards name it): the run in view, when it used the dataset in view
  function usesRun() { return cur.run && cur.ds && RUNS[cur.run].dataset === cur.ds ? cur.run : null; }
  function readerFrame(ds) {
    return frame("pdf:" + ds, "PDF reader", function (fr) {
      var R = D.reader, lib = new URL(D.libs.pdfjs, location.href).href, pdfs = {};
      Object.keys(files).forEach(function (p) { var f = files[p]; if (f.kind === "pdf" && f.data && p.indexOf("data/" + ds + "/") === 0) pdfs[p.split("/").pop()] = f.data; });
      window.__readers = window.__readers || {};
      window.__readers[ds] = { card: DS[ds].reader, pdfs: pdfs, uses: readerUses(ds), run: ds === cur.ds ? usesRun() : null };
      fr.name = ds;
      fr.srcdoc = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
        "<title>PDF reader</title>" + (document.getElementById("fonts") || document.querySelector("link[rel=stylesheet]") || {}).outerHTML +
        "<style>" + R.css + CHOSEN + "</style></head><body>" + R.body +
        tag(' src="' + lib + '/pdf.min.js"', "") + tag(' src="' + lib + '/pdf.worker.min.js"', "") +
        tag("", "(" + readerData.toString() + ")();") + tag("", $("cardview").textContent) + R.js.map(function (s) { return tag("", s); }).join("") + "</body></html>";
    });
  }
  // The run in view changed: the readers' pink, and the editor's colours when a file is shown again.
  function scopeChanged() {
    Object.keys(readers).forEach(function (ds) { if (readers[ds].ready) toPdf(ds, { type: "datacard:uses", uses: readerUses(ds), run: ds === cur.ds ? usesRun() : null }); });
  }

  // The graph: AutoDiscovery's viewer in its embed mode (?embed=1), a frame per run. A page from disk cannot reach
  // into its frame: the viewer says which node was chosen ({type: "autodiscovery:node", exp}) and selects the one
  // asked for ({type: "autodiscovery:select", exp}); it is sent its run's citations' data ({type:
  // "autodiscovery:cards"}) and says which citation in it was chosen ({type: "autodiscovery:open", id, to, exp}).
  function select(exp) {   // an experiment's panel in the graph; none: the graph alone
    var fr = cur.run && frames["graph:" + cur.run];
    if (fr) fr.contentWindow.postMessage({ type: "autodiscovery:select", exp: exp == null ? null : +exp }, "*");
    tabs.forEach(function (t) { if (t.path === GRAPH) t.hash = link(GRAPH, { exp: exp }); });
  }
  window.addEventListener("message", function (ev) {
    var d = ev.data, at = here(), key = frameOf(ev.source);
    if (!d || typeof d !== "object" || !key) return;
    var which = key.slice(key.indexOf(":") + 1);
    if (key.indexOf("pdf:") === 0) {
      var r = readers[which] = readers[which] || { ready: false, pending: [] };
      if (d.type === "datacard:ready") {
        r.ready = true;
        toPdf(which, { type: "datacard:uses", uses: readerUses(which), run: which === cur.ds ? usesRun() : null });
        r.pending.splice(0).forEach(function (m) { toPdf(which, m); });
      } else if (d.type === "datacard:exp" && d.exp != null) {
        if (d.id) openInExperiment(+d.exp, d.id); else if (GRAPH) go(GRAPH + "/" + (+d.exp) + "/summary.md");
      } else if (d.type === "datacard:ctx" && d.id) openInContext(d.id);
      else if (d.type === "datacard:file" && cards[d.id]) go(cards[d.id].file, { cite: d.id });
    } else if (d.type === "autodiscovery:open" && which === cur.run && cards[d.id]) {   // a citation in the viewer (links.js)
      if (d.to === "pdf" && cards[d.id].pdf) go(cards[d.id].pdf, { cite: d.id });
      else if (d.to === "ctx") openInContext(d.id);
      else if (d.to === "exp") openInExperiment(+d.exp, d.id);
      else go(cards[d.id].file, { cite: d.id });
    } else if (d.type === "autodiscovery:node" && !frames[key].hidden && which === cur.run) {   // a graph in view
      if (d.exp == null) { if (at.path === GRAPH && at.exp) go(GRAPH); }   // its panel closed in the viewer
      else if (at.path !== GRAPH || +at.exp !== d.exp) go(GRAPH, { exp: d.exp });
    }
  });

  // ---------------------------------------------------------------- a citation's card
  // The one card (cardview.js, as in the graph and the reader), for a citation in the editor and a table's
  // measurements: on hover, or from the keyboard, which is then in it (Escape gives it back). It is anchored to its
  // citation: `at` gives the citation's rectangle as it is now, or null once it has left the view; the card follows
  // it as the view scrolls and closes then.
  var pop = null, popTimer = null, popBack = null, popAt = null, heldBtn = null;
  // A removed sentence's mark (in a passage's text, in a view or a card): its own card, R#, by the mark, the keyboard
  // in it; Escape gives the mark back. A mark in a card opens the new card where that card was.
  function openHeld(btn) {
    var id = btn.getAttribute("data-dcv-held");
    if (!cards[id]) return;
    var inPop = pop && pop.contains(btn), r = btn.getBoundingClientRect();
    var back = inPop ? (popBack || function () {}) : function () { if (btn.isConnected) btn.focus(); };
    showCard(id, inPop ? function () { return r; } : elRect(btn), back);
    if (!inPop) { heldBtn = btn; btn.setAttribute("aria-expanded", "true"); }
  }
  $("pane").addEventListener("click", function (ev) { var b = ev.target.closest && ev.target.closest("[data-dcv-held]"); if (b) openHeld(b); });
  function cardCtx() {
    var cites = {}, counts = {}, removed = {};
    Object.keys(cards).forEach(function (id) {
      var c = cards[id], page = c.pdf && files[c.pdf] ? c.page : null;
      if (c.kind === "measurement") cites[id] = { text: c.text, measured: true, file: c.file };
      else if (c.kind === "snippet") cites[id] = { text: c.text, topic: c.topic, page: page, removed: c.removed, file: c.file };
      else if (c.kind === "withheld") cites[id] = { text: c.text, topic: c.topic, page: page, withheld: true, why: c.why, removed: c.removed, file: c.file };
      else removed[id] = { text: c.text, why: c.why, stage: c.stage, page: page, file: c.file };
      counts[id] = inContext(id).length;
    });
    return { cites: cites, sources: {}, uses: uses, citedBy: counts, run: usesRun(), removed: removed, finding: function (id) { return removed[id] || null; } };
  }
  function hideCard() {
    clearTimeout(popTimer);
    popAt = null;
    if (heldBtn) { heldBtn.setAttribute("aria-expanded", "false"); heldBtn = null; }
    if (!pop || pop.hidden) return;
    pop.hidden = true;
    if (popBack) { var back = popBack; popBack = null; back(); }
  }
  function leaveCard() { clearTimeout(popTimer); popTimer = setTimeout(hideCard, 250); }
  // The view scrolled: the card goes with its citation, and closes once it is out of view.
  var anchorQueued = false;
  function anchorCard() {
    if (!pop || pop.hidden || !popAt || anchorQueued) return;
    anchorQueued = true;
    requestAnimationFrame(function () {
      anchorQueued = false;
      if (!pop || pop.hidden || !popAt) return;
      var r = popAt();
      if (!r) { popBack = null; hideCard(); } else window.DatacardView.place(pop, r, { bounds: viewBounds() });
    });
  }
  // the area a card is kept in: the open file's view, under the tabs
  function viewBounds() { var v = $("view").getBoundingClientRect(); return { left: 0, top: v.top, right: document.documentElement.clientWidth, bottom: v.bottom }; }
  // An element's rectangle while it is in the view (the pane's visible part), else null.
  function elRect(node) {
    return function () {
      if (!node.isConnected) return null;
      var r = node.getBoundingClientRect(), v = $("view").getBoundingClientRect();
      return r.bottom < v.top || r.top > v.bottom || !r.width ? null : r;
    };
  }
  // `at`: the citation's rectangle, now (a function); `back`: from the keyboard, what takes the focus again when the
  // card closes.
  function showCard(id, at, back) {
    if (!window.DatacardView || !at()) return;
    if (!pop) {
      pop = el("div", { class: "wb-pop", role: "dialog", "aria-label": "Citation" });
      document.body.appendChild(pop);
      pop.addEventListener("mouseenter", function () { clearTimeout(popTimer); });
      pop.addEventListener("mouseleave", function () { if (!popBack) leaveCard(); });
      pop.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { ev.stopPropagation(); hideCard(); } });
      pop.addEventListener("focusout", function (ev) { if (popBack && !pop.contains(ev.relatedTarget)) { popBack = null; hideCard(); } });
      pop.addEventListener("click", function (ev) {
        var t = ev.target.closest ? ev.target : null;
        if (!t) return;
        var hd = t.closest("[data-dcv-held]");
        if (hd) return openHeld(hd);
        var x = t.closest("[data-dcv-close]"), pg = t.closest("[data-dcv-page]"), cx = t.closest("[data-dcv-ctx]"), ex = t.closest("[data-dcv-exp]"), fl = t.closest("[data-dcv-file]");
        if (x) return hideCard();
        if (fl) { popBack = null; hideCard(); return go(cards[fl.getAttribute("data-dcv-file")].file, { cite: fl.getAttribute("data-dcv-file") }); }   // its file, at it
        if (!pg && !cx && !ex) return;
        popBack = null;   // the view changes: the focus goes with it
        hideCard();
        if (pg) go(cards[pg.getAttribute("data-dcv-page")].pdf, { cite: pg.getAttribute("data-dcv-page") });
        else if (cx) openInContext(cx.getAttribute("data-dcv-ctx"));
        else openInExperiment(+ex.getAttribute("data-dcv-exp"), ex.getAttribute("data-dcv-for"));
      });
    }
    clearTimeout(popTimer);
    popBack = back || null;
    popAt = at;
    pop.textContent = "";
    pop.appendChild(window.DatacardView.card(id, cardCtx(), { close: true, page: true, pageLabel: "View in reader" }));
    pop.hidden = false;
    window.DatacardView.place(pop, at(), { bounds: viewBounds() });
    if (back) (pop.querySelector(".dcv-link") || pop.querySelector("button")).focus();
  }
  // the pane's own scroll (a Markdown preview, the context, a table): the card goes with its citation
  $("pane").addEventListener("scroll", anchorCard, { passive: true });
  addEventListener("resize", anchorCard);
  // A citation as a button (outside the editor): coloured as in it, its card on hover or focus, followed on a click.
  function citeBtn(id, label) {
    if (!cards[id]) return el("span", { class: "cite-missing" }, label || id);
    var b = el("button", { class: "link cite-" + tone(id), "data-cite": id }, label || id);
    b.onclick = function () { hideCard(); follow(id); };
    b.onmouseenter = b.onfocus = function () { clearTimeout(popTimer); popTimer = setTimeout(function () { showCard(id, elRect(b)); }, 250); };
    b.onmouseleave = b.onblur = leaveCard;
    return b;
  }

  // ---------------------------------------------------------------- the other kinds
  function showTable(f, pane) {
    var name = f.path.split("/").pop();
    pane.appendChild(el("p", { class: "sub" }, f.path.split("/").slice(-2, -1)[0] + " · first " + f.rows.length + " of " + f.count.toLocaleString() + " rows · " + f.columns.length + " columns"));
    var ps = Object.keys(cards).filter(function (id) { var c = cards[id]; return c.kind === "measurement" && c.text.indexOf(name + "`") >= 0; });
    if (ps.length) {
      var p = el("p", { class: "sub" }, "Measurements of this table: ");
      ps.forEach(function (id) { p.appendChild(citeBtn(id)); p.appendChild(document.createTextNode(" ")); });
      pane.appendChild(p);
    }
    var table = el("table", { class: "preview" }), thead = el("thead"), tbody = el("tbody"), head = el("tr");
    f.columns.forEach(function (c) { head.appendChild(el("th", { scope: "col" }, c)); });
    thead.appendChild(head);
    f.rows.forEach(function (r) {
      var tr = el("tr");
      r.forEach(function (v) { tr.appendChild(el("td", null, v == null ? "" : String(v))); });
      tbody.appendChild(tr);
    });
    table.appendChild(thead);
    table.appendChild(tbody);
    pane.appendChild(table);
  }
  // What a run's models cost, in the runs list: dollars, and the share of prompt tokens read from a cache; "—"
  // where its record has neither (its total row: [label, calls, prompt, cached, completion, usd]).
  var DASH = "—";
  function usd(v) { return v == null ? DASH : "$" + (v < 10 ? v.toFixed(2) : Math.round(v).toLocaleString()); }
  function cachedShare(row) { return row[3] == null || !row[2] ? DASH : Math.round(100 * row[3] / row[2]) + "%"; }

  // ---------------------------------------------------------------- a Markdown file, rendered
  // A file with two views has the switch at its top right (cardview.js's, the reader's own): a Markdown file,
  // Markdown | Preview; the description's metadata.json, Context | JSON; the evidence (or an older snippets.json),
  // JSON | By topic. One choice per kind for the session; "source" is the editor.
  var SWITCH = { md: [["source", "Markdown"], ["preview", "Preview"]], meta: [["context", "Context"], ["source", "JSON"]], snippets: [["source", "JSON"], ["topics", "By topic"]] };
  var VIEW = { md: "source", meta: "context", snippets: "source" };
  function kindOf(f) {
    if (!f || f.kind !== "text") return null;
    var ds = datasetOf(f.path), base = ds ? "data/" + ds + "/context/" : "\u0000";
    return f.lang === "markdown" ? "md" : ds && f.path === base + "metadata.json" && DS[ds].desc === f.path ? "meta"
      : f.path === base + "evidence.json" || f.path === base + "snippets.json" ? "snippets" : null;
  }
  // What a link was followed to in a rendered view: in view (its topic opened), and flashed.
  function landed(doc, id) {
    var hit = id && doc.querySelector('[data-cite="' + id + '"]');
    if (!hit) return;
    for (var d = hit.closest("details"); d; d = d.parentElement.closest("details")) d.open = true;
    hit.scrollIntoView({ block: "center" });
    hit.classList.add("reveal");
  }
  // The items of an evidence file (a theorizer store: each record of each extraction result) or an older snippets
  // file, as {id, topic, page, text}.
  function itemsOf(f) {
    var raw = JSON.parse(f.text), out = [];
    if (raw.extraction_results) {
      var res = raw.extraction_results;
      (Array.isArray(res) ? res : Object.keys(res).map(function (k) { return res[k]; })).forEach(function (r) {
        (r.extracted_data || []).forEach(function (x) { if (x.uuid) out.push({ id: x.uuid, topic: x.topic, page: x.page, text: String(x.text || "") }); });
      });
    } else (raw.data || []).forEach(function (it) { out.push({ id: it.id, topic: it.topic, page: it.page, text: (it.snippet || {}).text || "" }); });
    return out;
  }
  // The passages by topic: a section to each topic, open, that closes; each passage its ID (its card on hover, its
  // place in the PDF on a click), its page and its quote, a removed sentence's mark opening as in the card.
  function showTopics(f, at, pane) {
    var doc = pane.appendChild(el("article", { class: "md topics" })), groups = {}, order = [];
    itemsOf(f).forEach(function (it) {
      var t = it.topic || "other";
      if (!groups[t]) { groups[t] = []; order.push(t); }
      groups[t].push(it);
    });
    order.forEach(function (t) {
      var sec = doc.appendChild(el("details", { open: "" })), sum = sec.appendChild(el("summary"));
      sum.appendChild(el("span", { class: "topic" }, window.DatacardView.topicTitle(t)));
      sum.appendChild(el("span", { class: "count" }, " " + groups[t].length));
      groups[t].forEach(function (it) { sec.appendChild(snippetLine(it.id, it.text, it.page)); });
    });
    landed(doc, at.id);
  }
  function snippetLine(id, text, page) {
    var p = el("p", { class: "snippet" }), q = el("span", { class: "quote" });
    p.appendChild(citeBtn(id));
    p.appendChild(document.createTextNode(page != null ? " p. " + page + " " : " "));
    if (!window.DatacardView.fill(q, text || "", false, (cards[id] || {}).removed)) q.classList.add("is-quote");
    p.appendChild(q);
    return p;
  }
  // The description, out of metadata.json: the writer's summary, as a Markdown file's preview is; then, where the
  // build appended it, the list of every passage by topic ("All snippets"): a section to each topic that closes, each
  // passage as in By topic. A bar at the top jumps between the summary and each topic of the list; the list's own
  // head jumps back. (The list's citations are not what "Cited by" and green count.)
  function showContext(f, at, pane) {
    var text = JSON.parse(f.text).description || "", m = /(^|\n)#{1,6}[ \t]+All snippets[ \t]*(\n|$)/i.exec(text);
    if (!m) return showPreview({ path: f.path, text: text }, at, pane);
    var summary = text.slice(0, m.index), rest = text.slice(m.index + m[0].length), topics = [], t = null, entry = null;
    rest.split("\n").forEach(function (line) {
      var h = /^#{1,6}[ \t]+(.+?)\s*$/.exec(line), e = /^\s*\[([EPR]\d+)\]\s?(.*)$/.exec(line);
      if (h) { t = { name: h[1], items: [] }; topics.push(t); entry = null; return; }
      if (!t) { t = { name: "Other", items: [] }; topics.push(t); }
      if (e) { entry = { id: e[1], lines: [e[2]] }; t.items.push(entry); }
      else if (entry) entry.lines.push(line);
    });
    var nav = pane.appendChild(el("nav", { class: "jump", "aria-label": "Context" }));
    function jump(label, target) {
      var b = nav.appendChild(el("a", { href: "#" }, label));
      b.onclick = function (ev) { ev.preventDefault(); var x = $(target); if (x) { if (x.tagName === "DETAILS") x.open = true; x.scrollIntoView({ block: "start" }); (x.querySelector("summary") || x).focus({ preventScroll: true }); } };
    }
    jump("Summary", "ctx-summary");
    nav.appendChild(el("span", { class: "sep" }, "·"));
    jump("All snippets", "ctx-all");
    var top = pane.appendChild(el("div", { id: "ctx-summary", tabindex: "-1" }));
    showPreview({ path: f.path, text: summary }, { id: null }, top);
    var doc = pane.appendChild(el("article", { class: "md topics all", id: "ctx-all", tabindex: "-1" }));
    var head = doc.appendChild(el("h2", { class: "all-head" }, "All snippets "));
    var back = head.appendChild(el("a", { href: "#", class: "back" }, "Back to the summary"));
    back.onclick = function (ev) { ev.preventDefault(); $("ctx-summary").scrollIntoView({ block: "start" }); $("ctx-summary").focus({ preventScroll: true }); };
    topics.forEach(function (tp, i) {
      if (!tp.items.length) return;
      var sec = doc.appendChild(el("details", { open: "", id: "ctx-t" + i })), sum = sec.appendChild(el("summary"));
      sum.appendChild(el("span", { class: "topic" }, tp.name));
      sum.appendChild(el("span", { class: "count" }, " " + tp.items.length));
      tp.items.forEach(function (it) { sec.appendChild(snippetLine(it.id, it.lines.join("\n").trim(), (cards[it.id] || {}).page)); });
      nav.appendChild(el("span", { class: "sep" }, "·"));
      jump(tp.name + " " + tp.items.length, "ctx-t" + i);
    });
    // a link to an item: in the summary if it cites it there, else on its line in the list
    var hit = at.id && (top.querySelector('[data-cite="' + at.id + '"]') ? top : doc);
    if (hit) landed(hit, at.id);
  }
  function mdInline(parent, text, path) {
    var own = /\/withheld\/results\.md$/.test(path) ? "|\\bfrom E\\d+\\b" : "";   // where a removed sentence names its snippet
    var re = new RegExp("(`[^`]+`|\\*\\*[^*]+\\*\\*|\\*[^*\\s][^*]*\\*|\\[[^\\]]+\\]\\([^)\\s]+\\)|" + GROUP.source + own + ")");
    var m, rest = text;
    while ((m = re.exec(rest))) {
      if (m.index) window.DatacardView.fill(parent, rest.slice(0, m.index), true);
      var t = m[0], link_ = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(t);
      if (t.charAt(0) === "`") parent.appendChild(el("code", null, t.slice(1, -1)));
      else if (t.slice(0, 2) === "**") mdInline(parent.appendChild(el("strong")), t.slice(2, -2), path);
      else if (t.charAt(0) === "*") mdInline(parent.appendChild(el("em")), t.slice(1, -1), path);
      else if (link_) parent.appendChild(/^https?:/.test(link_[2]) ? el("a", { href: link_[2], rel: "noopener", target: "_blank" }, link_[1]) : document.createTextNode(link_[1]));
      else if (t.charAt(0) === "[") {   // a group of citations: each one a button, the brackets and commas kept
        var refs = new RegExp(REF, "g"), r, at = 1;
        parent.appendChild(document.createTextNode("["));
        while ((r = refs.exec(t))) {
          if (r.index > at) parent.appendChild(document.createTextNode(t.slice(at, r.index)));
          parent.appendChild(citeBtn(r[1]));   // shown short, [E128], whatever file it names
          at = r.index + r[0].length;
        }
        parent.appendChild(document.createTextNode(t.slice(at)));
      } else { parent.appendChild(document.createTextNode("from ")); parent.appendChild(citeBtn(t.slice(5))); }
      rest = rest.slice(m.index + t.length);
    }
    if (rest) window.DatacardView.fill(parent, rest, true);
  }
  function showPreview(f, at, pane) {
    var doc = pane.appendChild(el("article", { class: "md" }));
    window.DatacardView.ensureStyle();
    window.DatacardView.blocks(f.text).forEach(function (b) {
      if (typeof b !== "string") return void window.DatacardView.fill(doc, "| " + b.head.join(" | ") + " |\n|---|\n" + b.rows.map(function (r) { return "| " + r.join(" | ") + " |"; }).join("\n"));
      var lines = b.split("\n"), para = [], list = null, quote = null, m;
      function flush() { if (para.length) mdInline(doc.appendChild(el("p")), para.join(" "), f.path); para = []; }
      for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (!/^\s*([-*]|\d+\.)\s/.test(line)) list = null;
        if (!/^>/.test(line)) quote = null;
        if (/^```/.test(line)) {
          flush();
          var code = [];
          for (i++; i < lines.length && !/^```/.test(lines[i]); i++) code.push(lines[i]);
          doc.appendChild(el("pre", null, code.join("\n")));
        } else if ((m = /^(#{1,6})\s+(.*)$/.exec(line))) {
          flush();
          var h = doc.appendChild(el("h" + Math.min(4, m[1].length + 1)));   // the page's own title is its h1
          if (cards[m[2]] && cards[m[2]].file === f.path) h.appendChild(citeBtn(m[2])); else mdInline(h, m[2], f.path);
        } else if ((m = /^\s*([-*]|\d+\.)\s+(.*)$/.exec(line))) {
          flush();
          if (!list) list = doc.appendChild(el(/\d/.test(m[1]) ? "ol" : "ul"));
          mdInline(list.appendChild(el("li")), m[2], f.path);
        } else if (/^>/.test(line)) {
          flush();
          if (!quote) quote = doc.appendChild(el("blockquote"));
          mdInline(quote, line.replace(/^>\s?/, "") + " ", f.path);
        } else if (/^\s*(---+|\*\*\*+)\s*$/.test(line)) { flush(); doc.appendChild(el("hr")); }
        else if (!line.trim()) flush();
        else para.push(line.trim());
      }
      flush();
    });
    landed(doc, at.id);
  }

  // The runs: each with its name, status, experiments, the dataset it used and what its models cost (dollars, and
  // the share of its prompt tokens read from a cache). A plain table (the data previews' own).
  function showRuns(pane) {
    var ws = WS, table = el("table", { class: "preview runs" }), head = table.appendChild(el("thead")).appendChild(el("tr")), body = table.appendChild(el("tbody"));
    ["Run", "Name", "Status", "Experiments"].concat(ws ? ["Dataset"] : [], ["Cost"]).forEach(function (h) { head.appendChild(el("th", { scope: "col" }, h)); });
    Object.keys(RUNS).sort(function (a, b) { return a.localeCompare(b, undefined, { numeric: true }); }).map(function (k) { return RUNS[k]; }).forEach(function (r) {
      var tr = body.appendChild(el("tr")), base = "runs/" + r.slug;
      var to = r.href ? runHref(r.slug) : r.changed ? null : link(files[base + "/experiments"] ? base + "/experiments" : files[base + "/intent.md"] ? base + "/intent.md" : base + "/settings.json");
      tr.appendChild(el("td")).appendChild(to ? el("a", { href: to }, r.slug) : el("span", null, r.slug));
      [r.name, r.changed ? "Dataset changed since" : r.status, String(r.experiments)].forEach(function (v) { tr.appendChild(el("td", null, v)); });
      if (ws) tr.appendChild(el("td", null, r.dataset || DASH));
      var cost = tr.appendChild(el("td")), c = r.cost;
      cost.appendChild(document.createTextNode(c ? usd(c[5]) : DASH));
      if (c && c[5] != null) cost.appendChild(el("span", { class: "muted" }, " · " + cachedShare(c) + " cached"));
    });
    pane.appendChild(table);
  }


  // A view: what it needs loaded first (its run's or its dataset's file), then drawn, unless another was asked for
  // meanwhile.
  var showing = 0;
  function show() {
    var token = ++showing;
    ensure(here().path).then(function () { if (token === showing) render(); });
  }
  function render() {
    var at = here(), f = files[at.path], pane = $("pane"), exp;
    hideCard();
    scopeTo(at.path);
    exp = GRAPH && at.path.indexOf(GRAPH + "/") === 0 && /^(\d+)\//.exec(at.path.slice(GRAPH.length + 1));
    if (location.hash && location.hash !== link(at.path, { cite: at.id, exp: at.exp })) history.replaceState(null, "", link(at.path, { cite: at.id, exp: at.exp }));   // an older link, as it is written now
    document.title = (at.path === "runs" ? "Runs" : at.path.split("/").pop() + " · " + (cur.run || cur.ds || D.title));
    openTab(at.path);
    selectInTree(at.path);
    if (f.kind === "frame" && at.exp) revealFolder(GRAPH + "/" + at.exp);
    if (exp) select(exp[1]);   // an experiment's file: its node, chosen in the graph
    for (var k in frames) frames[k].hidden = true;
    if (narrow.matches) explorer(false);
    var kind = kindOf(f), view = kind ? VIEW[kind] : "source";
    $("md-view").hidden = !kind;
    $("md-view").textContent = "";
    if (kind) $("md-view").appendChild(window.DatacardView.segment("View", "data-view", SWITCH[kind], view));
    if (f.kind === "text" && view === "source") return showText(f, at);
    $("editor").hidden = true;
    pane.hidden = f.kind === "frame" || f.kind === "pdf";
    pane.scrollTop = 0;
    pane.textContent = "";
    var pad = el("div", { class: "pad" });
    if (f.kind === "text") { pane.hidden = false; pane.appendChild(pad); (view === "topics" ? showTopics : view === "context" ? showContext : showPreview)(f, at, pad); }
    else if (f.kind === "runs") { showRuns(pad); pane.appendChild(pad); }
    else if (f.kind === "table") { showTable(f, pad); pane.appendChild(pad); }
    else if (f.kind === "image") {
      pad.appendChild(el("img", { class: "figure", src: f.src, alt: "Figure: " + f.path.split("/").slice(2).join("/") }));
      pane.appendChild(pad);
    } else if (f.kind === "pdf") {
      var ds = datasetOf(f.path);
      readerFrame(ds);
      var mine = at.id && cards[at.id] && cards[at.id].pdf === f.path ? at.id : null;
      toPdf(ds, { type: "datacard:show", id: mine, open: !!mine, source: f.path.split("/").pop() });
    } else if (f.kind === "frame") {   // made once per run and kept, so the viewer keeps its place
      var key = "graph:" + cur.run;
      if (frames[key]) { frames[key].hidden = false; return select(at.exp); }
      frame(key, "Experiment graph", function (fr) {
        fr.src = f.src + "?embed=1" + (at.exp ? "#/?exp=" + at.exp : "");   // the viewer's embed mode
        fr.onload = function () {   // its run's citations' data, for links.js
          var c = cardCtx();
          fr.contentWindow.postMessage({ type: "autodiscovery:cards", cites: c.cites, findings: c.removed, uses: uses, citedBy: c.citedBy, run: c.run, cardview: $("cardview").textContent }, "*");
        };
      });
    }
  }

  // On a narrow screen the explorer is a drawer over the page: its button, a tap beside it or Escape closes it.
  function explorer(open) {
    $("explorer").classList.toggle("closed", !open);
    $("scrim").hidden = !open;
    $("files-toggle").setAttribute("aria-expanded", String(open));
  }
  $("files-toggle").onclick = function () {
    var open = $("explorer").classList.contains("closed");
    explorer(open);
    if (open) (document.querySelector("#tree li[tabindex='0']") || $("tree")).focus();
  };
  $("scrim").onclick = function () { explorer(false); };
  $("md-view").onclick = function (ev) {
    var b = ev.target.closest && ev.target.closest("[data-view]"), on = b && b.getAttribute("data-view"), kind = kindOf(files[here().path]);
    if (!b || !kind || VIEW[kind] === on) return;
    VIEW[kind] = on;
    show();
    $("md-view").querySelector('[data-view="' + on + '"]').focus();   // the keyboard stays on the switch
  };
  // The tree's edge, as an editor's sidebar: dragged, or moved by the arrow keys, between 180px and half the window;
  // a double click puts it back. The width is kept (localStorage, where there is one).
  (function () {
    var KEY = "autodiscovery.tree", edge = $("tree-size"), W = 280;
    function set(w, keep) {
      w = Math.round(Math.max(180, Math.min(innerWidth / 2, w)));
      document.documentElement.style.setProperty("--tree-w", w + "px");
      edge.setAttribute("aria-valuenow", String(w));
      edge.setAttribute("aria-valuemin", "180");
      edge.setAttribute("aria-valuemax", String(Math.round(innerWidth / 2)));
      edge.setAttribute("aria-valuetext", w + " pixels");
      if (keep) { try { if (w === W) localStorage.removeItem(KEY); else localStorage.setItem(KEY, String(w)); } catch (e) { /* not kept */ } }
    }
    function now() { return +edge.getAttribute("aria-valuenow"); }
    var kept = 0;
    try { kept = +localStorage.getItem(KEY); } catch (e) { /* no storage: the default */ }
    set(kept || W);
    edge.addEventListener("pointerdown", function (ev) { try { edge.setPointerCapture(ev.pointerId); } catch (e) { /* a pointer that cannot be held */ } edge.classList.add("drag"); ev.preventDefault(); });
    edge.addEventListener("pointermove", function (ev) { if (edge.classList.contains("drag")) set(ev.clientX); });
    edge.addEventListener("pointerup", function () { edge.classList.remove("drag"); set(now(), true); });
    edge.addEventListener("dblclick", function () { set(W, true); });
    edge.addEventListener("keydown", function (ev) {
      var to = { ArrowLeft: now() - 16, ArrowRight: now() + 16, Home: 180, End: innerWidth / 2 }[ev.key];
      if (to == null) return;
      ev.preventDefault();
      set(to, true);
    });
    addEventListener("resize", function () { set(now()); });
  })();
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape" || !narrow.matches || $("explorer").classList.contains("closed")) return;
    explorer(false);
    $("files-toggle").focus();
  });
  narrow.addEventListener("change", function () { explorer(!narrow.matches); });
  explorer(!narrow.matches);
  function start() {
    files.runs = files.runs || { path: "runs", kind: "runs" };
    setHome();
    if (HOME) OPEN["runs/" + HOME] = 1;
    if (HOME_DS) { OPEN["data/" + HOME_DS] = 1; OPEN["data/" + HOME_DS + "/context"] = 1; }
    setScope(HOME, HOME_DS);
    buildTree();
    window.addEventListener("hashchange", show);
    // The page opens on `runs`. A link to another file keeps `runs` open in a tab before it.
    var named = decodeURIComponent((/^#\/([^?]*)/.exec(location.hash) || [])[1] || "");
    var linked = /^#\/./.test(location.hash) && (files[named] || files[moved(named)]);   // (an older link: where it is now)
    if (!linked) history.replaceState(null, "", link(START));
    else if (linked.path !== START) tabs.push({ path: START, hash: link(START), preview: false });
    show();
  }
  // A run that is going on is watched: every 30 seconds runs/index.js is read again, and a run whose entry is newer
  // has its file read again; the tree, the runs and that run's graph show what is new.
  function watch() {
    var going = Object.keys(RUNS).some(function (k) { return /^running$/i.test(RUNS[k].status || ""); });
    if (!going) return;
    var before = {};
    Object.keys(RUNS).forEach(function (k) { before[k] = RUNS[k].updated; });
    loadData("runs/index.js", "index", true).then(function (x) {
      if (!x) return;
      applyIndex(x);
      var newer = Object.keys(RUNS).filter(function (k) { return before[k] !== RUNS[k].updated; });
      if (!newer.length) return;
      return Promise.all(newer.map(function (k) { return RUNS[k].loaded === false && before[k] != null ? ensureRun(k, true) : ensureRun(k, true); })).then(function () {
        newer.forEach(function (k) {
          var fr = frames["graph:" + k];
          if (!fr) return;
          if (fr.hidden) { fr.remove(); delete frames["graph:" + k]; }   // made again when next shown
          else fr.src = fr.getAttribute("src");   // the viewer reads its run's report again
        });
        buildTree();
        selectInTree(here().path);
        var at = here().path;
        if (at === START || newer.indexOf(runOf(at)) >= 0 && files[at] && files[at].kind !== "frame" && files[at].kind !== "text") render();
      });
    });
  }
  if (WS) {
    loadData("runs/index.js", "index", true).then(function (x) { applyIndex(x); start(); });
    setInterval(watch, 30000);
  } else start();
})();
