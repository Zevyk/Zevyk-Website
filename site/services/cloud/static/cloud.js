(function () {
  "use strict";
  var root = document.getElementById("cloud");
  if (!root) { return; }
  var S = JSON.parse(root.dataset.strings);
  var CSRF = root.dataset.csrf;
  var CHUNK = parseInt(root.dataset.chunk, 10);
  var Q_EDIT = root.dataset.quotaEdit === "1";
  var U = S.units.split(",");
  var st = { parent: 0, path: [], items: [], view: "list", q: "", search: false, quota: null, used: 0, tab: "files" };

  function $(sel, parent) { return (parent || document).querySelector(sel); }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function fmt(tpl, v) { return tpl.replace(/\{(\w+)\}/g, function (m, k) { return v[k] != null ? v[k] : m; }); }
  function bytes(n) { var i = 0; while (n >= 1024 && i < U.length - 1) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + U[i]; }
  function date(ts) { return ts ? new Date(ts * 1000).toLocaleDateString() : S.never; }
  function debounce(fn, ms) { var t; return function () { clearTimeout(t); t = setTimeout(fn, ms); }; }
  function errText(e) { return (S.err && S.err[e.message]) || S.err.generic; }
  function btn(label, cls, fn) { var b = el("button", "btn " + (cls || "ghost") + " small", label); b.type = "button"; b.addEventListener("click", fn); return b; }
  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }
  var msgTimer;
  function flash(text, bad) {
    var m = $("#msg"); m.hidden = !text; m.textContent = text || ""; m.classList.toggle("err", !!bad);
    clearTimeout(msgTimer); if (text) { msgTimer = setTimeout(function () { m.hidden = true; }, 5000); }
  }
  function fail(e) { if (e && e.message !== "cancelled" && e.message !== "session") { flash(errText(e), true); } }

  function api(path, opts) {
    opts = opts || {};
    var init = { credentials: "same-origin", cache: "no-store", method: opts.method || "GET", headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF } };
    if (opts.json !== undefined) { init.body = JSON.stringify(opts.json); init.headers["Content-Type"] = "application/json"; if (!opts.method) { init.method = "POST"; } }
    return fetch(path, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (d) {
        if (r.status === 401) { location.reload(); throw new Error("session"); }
        if (!r.ok) { var err = new Error((d && d.error) || "generic"); err.status = r.status; throw err; }
        return d;
      });
    });
  }
  function go(url) { var a = document.createElement("a"); a.href = url; a.download = ""; document.body.appendChild(a); a.click(); a.remove(); }

  // ── Quota ────────────────────────────────────────────────────────────
  function showQuota() {
    var bar = $("#q-bar"), unl = st.quota === null;
    $("#q-text").textContent = unl ? fmt(S.used_unl, { used: bytes(st.used) }) : fmt(S.used_of, { used: bytes(st.used), quota: bytes(st.quota) });
    bar.hidden = unl;
    $("#q-hint").textContent = unl ? "" : fmt(S.left, { n: bytes(Math.max(0, st.quota - st.used)) });
    if (!unl) {
      var pct = st.quota ? Math.min(100, st.used * 100 / st.quota) : 100;
      $("i", bar).style.width = pct + "%";
      bar.classList.toggle("warn", pct >= 80 && pct < 95); bar.classList.toggle("danger", pct >= 95);
    }
  }

  // ── Onglets ──────────────────────────────────────────────────────────
  var loaders = { files: load, shares: loadShares, trash: loadTrash, quotas: loadQuotas };
  function tab(name) {
    st.tab = name;
    [].forEach.call(document.querySelectorAll("[data-tab]"), function (b) { b.classList.toggle("active", b.dataset.tab === name); });
    [].forEach.call(document.querySelectorAll("[data-panel]"), function (p) { p.hidden = p.dataset.panel !== name; });
    if (loaders[name]) { loaders[name](); }
  }
  [].forEach.call(document.querySelectorAll("[data-tab]"), function (b) { b.addEventListener("click", function () { tab(b.dataset.tab); }); });

  // ── Fichiers : liste, chemin, grille ─────────────────────────────────
  function load() {
    return api("api/list?parent=" + st.parent + (st.q ? "&q=" + encodeURIComponent(st.q) : "")).then(function (d) {
      st.parent = d.parent; st.path = d.path; st.items = d.items; st.search = d.search; st.quota = d.quota; st.used = d.used;
      if (d.view !== st.view) { st.view = d.view; }
      showQuota(); render();
    }).catch(function (e) { fail(e); if (e.message === "not_found" && st.parent) { st.parent = 0; load(); } });
  }
  function openDir(id) { st.parent = id; st.q = ""; $("#search").value = ""; load(); }
  // Icône du type de fichier (services/cloud/static/icons/) : un dossier, ou image, vidéo, audio, pdf, texte, archive, sinon un fichier quelconque.
  var KINDS = { image: 1, video: 1, audio: 1, pdf: 1, text: 1, archive: 1 };
  function icon(it, cls) { return Zevyk.asset("cloud", "icons/" + (it.dir ? "folder" : KINDS[it.kind] ? it.kind : "file") + ".svg", cls); }
  function previewable(it) { return !it.dir && ["image", "video", "audio", "pdf", "text"].indexOf(it.kind) >= 0; }

  function renderPath() {
    var nav = $("#path"); clear(nav);
    if (st.search) { nav.appendChild(el("strong", null, fmt(S.results, { q: st.q }))); return; }
    var crumbs = [{ id: 0, name: S.root }].concat(st.path);
    crumbs.forEach(function (c, i) {
      if (i) { nav.appendChild(el("i", null, "/")); }
      var home = c.id === 0 ? Zevyk.icon("home") : null;
      if (i === crumbs.length - 1) { var cur = el("strong", null, c.name); if (home) { Zevyk.prepend(cur, home); } nav.appendChild(cur); return; }
      var b = el("button", null, c.name); b.type = "button"; if (home) { Zevyk.prepend(b, home); } b.addEventListener("click", function () { openDir(c.id); }); nav.appendChild(b);
    });
  }
  function render() {
    renderPath();
    $("#up").disabled = !st.parent || st.search;
    [].forEach.call(document.querySelectorAll("[data-view]"), function (b) { b.classList.toggle("on", b.dataset.view === st.view); });
    var grid = st.view === "grid";
    $("#listv").hidden = grid; $("#gridv").hidden = !grid;
    var body = $("#list"), gv = $("#gridv"); clear(body); clear(gv);
    var empty = $("#empty"); empty.hidden = st.items.length > 0; empty.textContent = st.search ? S.no_results : S.empty;
    st.items.forEach(function (it) { if (grid) { gv.appendChild(tile(it)); } else { body.appendChild(row(it)); } });
  }
  function open(it) { if (it.dir) { openDir(it.id); } else if (previewable(it)) { preview(it); } else { go("api/file/" + it.id); } }
  function nameLink(it) {
    var b = Zevyk.prepend(el("button", "cl-link", it.name), icon(it)); b.type = "button"; b.addEventListener("click", function () { open(it); });
    return b;
  }
  function row(it) {
    var tr = el("tr"), n = el("td"), a = el("td", "act");
    n.appendChild(nameLink(it));
    if (it.where) { n.appendChild(el("div", "small muted", "/" + it.where)); }
    tr.appendChild(n); tr.appendChild(el("td", "muted", it.dir ? "—" : bytes(it.size))); tr.appendChild(el("td", "muted", date(it.mtime)));
    if (!it.dir) {
      if (previewable(it)) { a.appendChild(btn(S.preview, "ghost", function () { preview(it); })); a.appendChild(document.createTextNode(" ")); }
      a.appendChild(btn(S.download, "ghost", function () { go("api/file/" + it.id); })); a.appendChild(document.createTextNode(" "));
      a.appendChild(btn(S.share, "ghost", function () { shareDialog(it); })); a.appendChild(document.createTextNode(" "));
    }
    var more = btn("⋯", "ghost", function (e) { menu(e, it); }); more.title = S.more; a.appendChild(more); tr.appendChild(a);
    return tr;
  }
  function tile(it) {
    var d = el("div", "cl-tile"), b = el("button", "cl-link"), more = btn("⋯", "ghost", function (e) { menu(e, it); });
    b.type = "button"; var th = el("div", "t"); th.appendChild(icon(it)); b.appendChild(th); b.appendChild(el("span", "n", it.name));
    b.appendChild(el("span", "small muted", it.dir ? S.folder : bytes(it.size)));
    b.style.width = "100%"; b.addEventListener("click", function () { open(it); });
    more.className += " m"; more.title = S.more; d.appendChild(b); d.appendChild(more);
    return d;
  }

  // ── Menu ⋯, fenêtres ─────────────────────────────────────────────────
  function menu(e, it) {
    e.stopPropagation();
    var m = $("#menu"); clear(m);
    var acts = [];
    if (it.dir) { acts.push([S.download_zip, function () { go("api/zip/" + it.id); }]); } else { acts.push([S.download, function () { go("api/file/" + it.id); }]); }
    acts.push([S.share, function () { shareDialog(it); }], [S.rename, function () { rename(it); }], [S.move, function () { moveDialog(it); }],
      [S.trash, function () { api("api/trash", { json: { id: it.id } }).then(load).catch(fail); }]);
    acts.forEach(function (a) { var b = el("button", null, a[0]); b.type = "button"; b.addEventListener("click", function () { m.hidden = true; a[1](); }); m.appendChild(b); });
    m.hidden = false;
    var r = e.currentTarget.getBoundingClientRect();
    m.style.top = Math.min(r.bottom + 4, window.innerHeight - m.offsetHeight - 8) + "px";
    m.style.left = Math.max(8, Math.min(r.right - m.offsetWidth, window.innerWidth - m.offsetWidth - 8)) + "px";
  }
  document.addEventListener("click", function () { $("#menu").hidden = true; });
  function modal(title, body, foot) {
    $("#m-title").textContent = title; $("#m-close").textContent = S.close;
    var b = $("#m-body"), f = $("#m-foot"); clear(b); clear(f);
    if (body) { b.appendChild(body); } (foot || []).forEach(function (x) { f.appendChild(x); });
    $("#modal").hidden = false;
  }
  function closeModal() { $("#modal").hidden = true; clear($("#m-body")); }
  $("#m-close").addEventListener("click", closeModal);
  $("#modal").addEventListener("click", function (e) { if (e.target === this) { closeModal(); } });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") { closeModal(); $("#menu").hidden = true; } });

  function preview(it) {
    var box = el("div"), url = "api/file/" + it.id + "?inline=1";
    if (it.kind === "image") { var im = el("img"); im.src = url; im.alt = it.name; box.appendChild(im); }
    else if (it.kind === "video") { var v = el("video"); v.controls = true; v.src = url; box.appendChild(v); }
    else if (it.kind === "audio") { var au = el("audio"); au.controls = true; au.src = url; box.appendChild(au); }
    else if (it.kind === "pdf") { window.open(url, "_blank", "noopener"); return; }
    else {
      var pre = el("pre"); box.appendChild(pre);
      api("api/text/" + it.id).then(function (d) { pre.textContent = d.text + (d.truncated ? "\n" + S.truncated : ""); }).catch(function (e) { pre.textContent = errText(e); });
    }
    modal(it.name, box, [btn(S.download, "ghost", function () { go("api/file/" + it.id); })]);
  }
  function rename(it) {
    var name = window.prompt(S.rename_prompt, it.name);
    if (name && name !== it.name) { api("api/rename", { json: { id: it.id, name: name } }).then(load).catch(fail); }
  }
  function moveDialog(it) {
    var cur = 0, box = el("div"), crumb = el("div", "small muted"), list = el("div"), ok = btn(S.move_here, "primary", function () {
      api("api/move", { json: { id: it.id, parent: cur } }).then(function () { closeModal(); load(); }).catch(fail);
    });
    box.appendChild(crumb); box.appendChild(list);
    function show() {
      api("api/list?parent=" + cur).then(function (d) {
        crumb.textContent = "/" + d.path.map(function (p) { return p.name; }).join("/");
        clear(list);
        if (cur) { var up = Zevyk.prepend(el("button", "cl-link", ".."), Zevyk.icon("up")); up.type = "button"; up.addEventListener("click", function () { cur = d.path.length > 1 ? d.path[d.path.length - 2].id : 0; show(); }); list.appendChild(up); list.appendChild(el("br")); }
        d.items.filter(function (x) { return x.dir && x.id !== it.id; }).forEach(function (x) {
          var b = Zevyk.prepend(el("button", "cl-link", x.name), icon({ dir: true })); b.type = "button"; b.addEventListener("click", function () { cur = x.id; show(); });
          list.appendChild(b); list.appendChild(el("br"));
        });
      }).catch(fail);
    }
    show(); modal(S.move_title, box, [ok]);
  }
  function shareDialog(it) {
    var box = el("div"), sel = el("select", "cl-inp"), pw = el("input", "cl-inp"), out = el("div");
    [["1", S.exp_1], ["7", S.exp_7], ["30", S.exp_30], ["", S.exp_never]].forEach(function (o) { var op = el("option", null, o[1]); op.value = o[0]; sel.appendChild(op); });
    sel.value = "7"; pw.type = "password"; pw.placeholder = S.password_opt; pw.autocomplete = "new-password";
    var l1 = el("label", "small muted", S.expiry + " "), mk = btn(S.create_share, "primary", function () {
      api("api/share", { json: { id: it.id, days: sel.value ? parseInt(sel.value, 10) : null, password: pw.value } }).then(function (d) {
        clear(out); out.className = "cl-card-in";
        var code = el("input", "cl-inp"); code.readOnly = true; code.value = d.token; code.style.width = "100%";
        out.appendChild(el("div", "small muted", S.share_code)); out.appendChild(code); out.appendChild(el("p", "small muted", S.share_hint));
        out.appendChild(btn(S.copy_code, "ghost", function () { copy(d.token); }));
      }).catch(fail);
    });
    l1.appendChild(sel); box.appendChild(l1); box.appendChild(el("br")); box.appendChild(pw); box.appendChild(out);
    modal(fmt(S.share_title, { name: it.name }), box, [mk]);
  }
  function copy(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(text).then(function () { flash(S.copied); }, function () { window.prompt(S.share_code, text); }); }
    else { window.prompt(S.share_code, text); }
  }

  // ── Barre d'outils ───────────────────────────────────────────────────
  $("#up").addEventListener("click", function () { openDir(st.path.length > 1 ? st.path[st.path.length - 2].id : 0); });
  $("#search").addEventListener("input", debounce(function () { st.q = $("#search").value.trim(); load(); }, 250));
  [].forEach.call(document.querySelectorAll("[data-view]"), function (b) {
    b.addEventListener("click", function () { st.view = b.dataset.view; render(); api("api/view", { json: { view: st.view } }).catch(function () {}); });
  });
  $("#mkdir").addEventListener("click", function () {
    var name = window.prompt(S.new_prompt, "");
    if (name) { api("api/folder", { json: { parent: st.parent, name: name } }).then(load).catch(fail); }
  });

  // ── Envoi par morceaux ───────────────────────────────────────────────
  var queue = [], busy = false;
  function enqueue(files) { [].forEach.call(files, function (f) { queue.push({ file: f, parent: st.parent }); }); pump(); }
  function pump() {
    if (busy || !queue.length) { return; }
    busy = true;
    uploadOne(queue.shift()).catch(fail).then(function () { busy = false; pump(); });
  }
  function uploadRow(job) {
    var box = el("div", "cl-up"), label = el("div"), bar = el("div", "cl-bar"), fill = el("i"), cancel = btn("", "ghost", function () {
      job.cancelled = true; if (job.id) { api("api/upload/" + job.id, { method: "DELETE" }).catch(function () {}); }
    });
    cancel.appendChild(Zevyk.icon("close")); cancel.setAttribute("aria-label", S.cancel || ""); cancel.title = S.cancel || "";
    var txt = el("span"); label.appendChild(Zevyk.icon("upload")); label.appendChild(txt);
    bar.appendChild(fill); box.appendChild(label); box.appendChild(bar); box.appendChild(cancel); $("#uploads").appendChild(box);
    function set(p) { txt.textContent = fmt(S.uploading, { name: job.file.name, pct: Math.round(p * 100) }); fill.style.width = Math.round(p * 100) + "%"; }
    set(0);
    return { set: set, done: function () { box.remove(); } };
  }
  function uploadOne(job) {
    var row = uploadRow(job);
    return api("api/upload/start", { json: { parent: job.parent, name: job.file.name, size: job.file.size } }).then(function (r) {
      job.id = r.id; return sendFrom(job, row, 0);
    }).then(function () {
      return api("api/upload/" + job.id + "/finish", { method: "POST", json: {} });
    }).then(function () {
      row.done(); flash(fmt(S.upload_done, { name: job.file.name }));
      if (st.tab === "files") { load(); }
    }, function (e) {
      row.done(); if (job.cancelled) { flash(S.cancelled); load(); return; } throw e;
    });
  }
  function sendFrom(job, row, offset) {
    if (job.cancelled) { return Promise.reject(new Error("cancelled")); }
    if (offset >= job.file.size) { return Promise.resolve(); }
    var end = Math.min(offset + CHUNK, job.file.size);
    return putChunk(job, offset, job.file.slice(offset, end), 0).then(function () { row.set(end / job.file.size); return sendFrom(job, row, end); });
  }
  function putChunk(job, offset, blob, tries) {
    return fetch("api/upload/" + job.id + "/" + offset, { method: "PUT", body: blob, credentials: "same-origin",
      headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF, "Content-Type": "application/octet-stream" } }).then(function (r) {
      if (r.status === 401) { location.reload(); throw new Error("session"); }
      if (r.ok) { return; }
      return r.json().catch(function () { return null; }).then(function (d) {
        var e = new Error((d && d.error) || "generic");
        if (e.message === "bad_offset") {           // le morceau est peut-être déjà arrivé : on le vérifie avant d'abandonner
          return api("api/upload/" + job.id).then(function (s) { if (s.received === offset + blob.size) { return; } throw e; });
        }
        throw e;
      });
    }, function (netErr) {
      if (tries >= 3 || job.cancelled) { throw netErr; }
      return new Promise(function (res) { setTimeout(res, 1000 * (tries + 1)); }).then(function () { return putChunk(job, offset, blob, tries + 1); });
    });
  }
  $("#pick").addEventListener("click", function () { $("#file").click(); });
  $("#file").addEventListener("change", function () { enqueue(this.files); this.value = ""; });
  var drop = $("#drop");
  ["dragenter", "dragover"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
  ["dragleave", "drop"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
  drop.addEventListener("drop", function (e) { if (e.dataTransfer && e.dataTransfer.files.length) { enqueue(e.dataTransfer.files); } });
  window.addEventListener("dragover", function (e) { e.preventDefault(); });
  window.addEventListener("drop", function (e) { e.preventDefault(); });

  // ── Partages ─────────────────────────────────────────────────────────
  function loadShares() {
    api("api/shares").then(function (d) {
      var body = $("#shares"); clear(body);
      $("#shares-empty").hidden = d.items.length > 0; $("#shares-empty").textContent = S.no_share;
      d.items.forEach(function (s) {
        var tr = el("tr"), a = el("td", "act");
        tr.appendChild(Zevyk.prepend(el("td", null, s.name), icon(s)));
        tr.appendChild(el("td", "muted", s.expires ? fmt(S.expires, { d: date(s.expires) }) : S.never));
        tr.appendChild(el("td", null, s.protected ? S.yes : S.no));
        a.appendChild(btn(S.copy_code, "ghost", function () { copy(s.token); })); a.appendChild(document.createTextNode(" "));
        a.appendChild(btn(S.stop_share, "danger", function () { api("api/share/stop", { json: { token: s.token } }).then(loadShares).catch(fail); }));
        tr.appendChild(a); body.appendChild(tr);
      });
    }).catch(fail);
  }
  $("#open-code").addEventListener("click", function () {
    var code = $("#code").value.trim(), out = $("#open-result"); clear(out);
    if (!code) { return; }
    api("api/shared/" + encodeURIComponent(code)).then(function (d) {
      out.className = "cl-card-in";
      out.appendChild(Zevyk.prepend(el("div", null, fmt(S.shared_info, { name: d.name, size: d.dir ? S.folder : bytes(d.size) })), icon(d)));
      var pw = el("input", "cl-inp"); pw.type = "password"; pw.placeholder = S.password; pw.autocomplete = "off"; pw.hidden = !d.locked;
      out.appendChild(pw);
      out.appendChild(btn(S.unlock, "primary", function () {
        api("api/shared/" + encodeURIComponent(code) + "/unlock", { json: { password: pw.value } }).then(function (t) {
          go("api/shared/" + encodeURIComponent(code) + "/download?ticket=" + encodeURIComponent(t.ticket));
        }).catch(fail);
      }));
    }).catch(function (e) { out.className = ""; fail(e); });
  });

  // ── Corbeille ────────────────────────────────────────────────────────
  function loadTrash() {
    api("api/trash").then(function (d) {
      var body = $("#trash"); clear(body);
      $("#trash-empty").hidden = d.items.length > 0; $("#trash-empty").textContent = S.empty_trash;
      d.items.forEach(function (it) {
        var tr = el("tr"), a = el("td", "act");
        tr.appendChild(Zevyk.prepend(el("td", null, it.name), icon(it))); tr.appendChild(el("td", "muted", it.dir ? "—" : bytes(it.size))); tr.appendChild(el("td", "muted", date(it.trashed)));
        a.appendChild(btn(S.restore, "ghost", function () { api("api/restore", { json: { id: it.id } }).then(loadTrash).catch(fail); })); a.appendChild(document.createTextNode(" "));
        a.appendChild(btn(S.purge, "danger", function () {
          if (window.confirm(fmt(S.confirm_purge, { name: it.name }))) { api("api/purge", { json: { id: it.id } }).then(refreshQuota).then(loadTrash).catch(fail); }
        }));
        tr.appendChild(a); body.appendChild(tr);
      });
    }).catch(fail);
  }
  function refreshQuota() { return api("api/list?parent=" + st.parent).then(function (d) { st.quota = d.quota; st.used = d.used; showQuota(); }); }
  $("#empty-trash").addEventListener("click", function () {
    if (window.confirm(S.confirm_empty)) { api("api/trash/empty", { method: "POST", json: {} }).then(refreshQuota).then(loadTrash).catch(fail); }
  });

  // ── Quotas (admin) ───────────────────────────────────────────────────
  function loadQuotas() {
    if (!Q_EDIT) { return; }
    api("api/quotas?q=" + encodeURIComponent($("#q-search").value.trim())).then(function (d) {
      var body = $("#quotas"); clear(body);
      d.users.forEach(function (u) {
        var tr = el("tr"), a = el("td", "act"), q = el("td");
        tr.appendChild(el("td", null, u.pseudo)); tr.appendChild(el("td", null)).appendChild(el("span", "cl-pill", S.roles[u.role] || u.role));
        tr.appendChild(el("td", null, bytes(u.used)));
        if (u.unlimited) { q.className = "muted"; q.textContent = S.role_unl; tr.appendChild(q); tr.appendChild(el("td", "act muted", "—")); body.appendChild(tr); return; }
        var inp = el("input", "cl-inp"); inp.type = "number"; inp.min = "0"; inp.step = "0.1"; inp.style.width = "6rem"; inp.value = +(u.quota / 1073741824).toFixed(2);
        q.appendChild(inp); q.appendChild(document.createTextNode(" " + U[3] + (u.custom ? " (" + S.custom + ")" : ""))); tr.appendChild(q);
        a.appendChild(btn(S.saved.replace(".", ""), "primary", function () {
          api("api/quotas/" + u.id, { json: { gb: parseFloat(inp.value) } }).then(function () { flash(S.saved); loadQuotas(); }).catch(fail);
        })); a.appendChild(document.createTextNode(" "));
        if (u.custom) { a.appendChild(btn(S.reset, "ghost", function () { api("api/quotas/" + u.id, { json: { gb: null } }).then(loadQuotas).catch(fail); })); }
        tr.appendChild(a); body.appendChild(tr);
      });
    }).catch(fail);
  }
  if (Q_EDIT) { $("#q-search").addEventListener("input", debounce(loadQuotas, 300)); }

  tab("files");
})();
