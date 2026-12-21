(function () {
  "use strict";
  var root = document.getElementById("tr");
  if (!root) { return; }
  var BASE = root.dataset.base, CSRF = root.dataset.csrf, STAFF = root.dataset.staff === "1", M = JSON.parse(root.dataset.t);

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) { n.className = cls; }
    if (text !== undefined) { n.textContent = text; }
    return n;
  }
  function fmt(s, v) { return s.replace(/\{(\w+)\}/g, function (m, k) { return k in v ? v[k] : m; }); }
  function api(path, body) {
    var init = { credentials: "same-origin", cache: "no-store", headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF } };
    if (body !== undefined) { init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    return fetch(BASE + path, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (d) {
        if (r.status === 401) { location.reload(); throw new Error("session"); }
        if (!r.ok) { var e = new Error((d && d.error) || "generic"); e.data = d || {}; throw e; }
        return d;
      });
    });
  }
  function errText(e) { var t = M["err_" + e.message] || M.generic; return e.data && e.data.key ? t + " (" + e.data.key + ")" : t; }
  function say(node, text, bad) { node.textContent = text || ""; node.className = "tr-msg" + (bad ? " err" : ""); }
  function badge(kind, label) { return el("span", "tr-badge " + kind, label); }
  function button(label, cls, fn) { var b = el("button", "btn " + (cls || ""), label); b.type = "button"; b.addEventListener("click", fn); return b; }
  function option(value, label, disabled) { var o = el("option", "", label); o.value = value; o.disabled = !!disabled; return o; }
  function day(ts) { return new Date(ts * 1000).toLocaleDateString(document.documentElement.lang || undefined); }

  /* ── Automatique + langues ─────────────────────────────────────── */
  function pageAuto() {
    var sel = $("tr-lang"), treesBox = $("tr-trees"), start = $("tr-start"), cancel = $("tr-cancel"), msg = $("tr-msg");
    var prog = $("tr-progress"), bar = $("tr-bar"), count = $("tr-count"), logEl = $("tr-log"), list = $("tr-langlist"), search = $("tr-search");
    var data = null, timer = null, running = false;

    function lang(code) { return data.languages.filter(function (l) { return l.code === code; })[0]; }
    function checked() { return Array.prototype.map.call(treesBox.querySelectorAll("input:checked"), function (i) { return i.value; }); }
    function todo(l, trees) { return trees.reduce(function (n, t) { return n + ((l && l.pending[t]) || 0); }, 0); }
    function renderTrees() {
      var l = lang(sel.value), keep = checked().length ? checked() : data.trees;
      treesBox.textContent = "";
      data.trees.forEach(function (t) {
        var label = el("label", "tr-chk"), box = document.createElement("input");
        box.type = "checkbox"; box.value = t; box.checked = keep.indexOf(t) >= 0; box.addEventListener("change", refreshStart);
        label.appendChild(box);
        label.appendChild(el("span", "", t + "/lang"));
        label.appendChild(el("span", "tr-mono", fmt(M.changed_keys, { n: (l && l.pending[t]) || 0 })));
        if (data.writable && data.writable[t] === false) { box.checked = false; box.disabled = true; label.appendChild(el("span", "tr-badge review", M.read_only)); }
        treesBox.appendChild(label);
      });
      refreshStart();
    }
    function refreshStart() {
      var n = data ? todo(lang(sel.value), checked()) : 0;
      start.textContent = n ? fmt(M.translate_n, { n: n }) : M.up_to_date;
      start.disabled = !n || running;
    }
    function renderSelect() {
      var cur = sel.value;
      sel.textContent = "";
      data.languages.filter(function (l) { return l.code !== "en" && l.status !== "disabled"; }).forEach(function (l) {
        sel.appendChild(option(l.code, l.name + " (" + l.code + ") · " + fmt(M.changed_keys, { n: todo(l, data.trees) })));
      });
      if (cur) { sel.value = cur; }
    }
    function setStatus(code, status) {
      api("/api/lang/" + code + "/status", { status: status }).then(load, function (e) { say(msg, errText(e), true); });
    }
    function renderList() {
      var q = search.value.trim().toLowerCase();
      list.textContent = "";
      data.languages.filter(function (l) { return !q || l.name.toLowerCase().indexOf(q) >= 0 || l.code.indexOf(q) >= 0; }).forEach(function (l) {
        var row = el("div", "tr-line"), name = el("div", "grow");
        name.appendChild(el("b", "", l.name));
        name.appendChild(document.createTextNode(" "));
        name.appendChild(el("span", "tr-mono", l.code));
        row.appendChild(name);
        if (l.proposals) { row.appendChild(el("span", "tr-note", fmt(M.proposals_n, { n: l.proposals }))); }
        row.appendChild(badge(l.status, M["st_" + l.status]));
        if (l.code !== "en") {
          if (l.status === "live") { row.appendChild(button(M.deactivate, "", function () { setStatus(l.code, "disabled"); })); }
          else if (l.status === "draft") { row.appendChild(button(M.activate, "", function () { setStatus(l.code, "live"); })); }
          else { row.appendChild(button(M.reactivate, "", function () { setStatus(l.code, "reactivate"); })); }
        }
        list.appendChild(row);
      });
    }
    function showJob(job) {
      running = job.running;
      prog.hidden = !(job.running || job.total);
      bar.max = job.total || 1;
      bar.value = job.done + job.failed;
      count.textContent = (job.done + job.failed) + " / " + job.total;
      logEl.textContent = job.log.join("\n");
      cancel.hidden = !job.running;
      refreshStart();
    }
    function tick() {
      api("/api/auto/status").then(function (job) {
        showJob(job);
        if (job.running) { timer = setTimeout(tick, 1500); return; }
        var text = fmt(M.finished, { done: job.done, failed: job.failed });
        if (job.pa_push === true) { text += " " + M.pa_push_sent; } else if (job.pa_push === false) { text += " " + M.pa_push_na; }
        if (job.error) { say(msg, (M["err_" + job.error] || M.generic) + " " + text, true); load(true); return; }
        if (job.stopped) { text = fmt(M.stopped, { reason: job.stopped }) + " " + text; }
        say(msg, text, job.failed > 0 || !!job.stopped);
        load(true);
      }, function (e) { say(msg, errText(e), true); });
    }
    function load(keepMsg) {
      return api("/api/overview").then(function (d) {
        data = d;
        renderSelect(); renderTrees(); renderList();
        if (!keepMsg) { say(msg, ""); }
        showJob(d.job);
        if (d.job.running && !timer) { timer = setTimeout(tick, 1500); }
        if (!d.job.running) { timer = null; }
      }, function (e) { say(msg, errText(e), true); });
    }
    sel.addEventListener("change", renderTrees);
    search.addEventListener("input", function () { if (data) { renderList(); } });
    start.addEventListener("click", function () {
      api("/api/auto/start", { lang: sel.value, trees: checked() }).then(function () {
        say(msg, M.running); running = true; refreshStart(); timer = setTimeout(tick, 400);
      }, function (e) { say(msg, errText(e), true); });
    });
    cancel.addEventListener("click", function () { api("/api/auto/cancel", {}).then(function () { say(msg, M.cancelled); }); });
    $("tr-create").addEventListener("click", function () {
      var out = $("tr-newmsg");
      api("/api/lang", { code: $("tr-newcode").value, name: $("tr-newname").value }).then(function () {
        $("tr-newcode").value = ""; $("tr-newname").value = ""; say(out, M.created); load();
      }, function (e) { say(out, errText(e), true); });
    });
    load();
  }

  /* ── Éditeur manuel ────────────────────────────────────────────── */
  function pageManual() {
    var src = $("tr-src"), tgt = $("tr-tgt"), tree = $("tr-tree"), file = $("tr-file"), flt = $("tr-flt");
    var rows = $("tr-rows"), saveBtn = $("tr-save"), note = $("tr-note"), msg = $("tr-msg"), editor = $("tr-editor"), empty = $("tr-empty");
    var meta = null, dirty = {};

    function fillLangs(box, items, other, keep) {
      box.textContent = "";
      items.forEach(function (l) { box.appendChild(option(l.code, l.name + " (" + l.code + ")" + (l.code === other ? " · " + M.same_lang : ""), l.code === other)); });
      var ok = items.some(function (l) { return l.code === keep && l.code !== other; });
      box.value = ok ? keep : (items.filter(function (l) { return l.code !== other; })[0] || { code: "" }).code;
    }
    function syncLangs() {
      var s = src.value, t = tgt.value;
      fillLangs(src, meta.sources, t, s);
      fillLangs(tgt, meta.targets, src.value, t);
      fillLangs(src, meta.sources, tgt.value, src.value);
    }
    function fillFiles() {
      file.textContent = "";
      (meta.files[tree.value] || []).forEach(function (f) { file.appendChild(option(f, f)); });
    }
    function refreshSave() {
      var n = Object.keys(dirty).length;
      saveBtn.textContent = STAFF ? M.save : M.send_validation;
      saveBtn.disabled = !n;
      note.textContent = n ? fmt(STAFF ? M.unsent_staff : M.unsent_member, { n: n }) : "";
    }
    function render(d) {
      rows.textContent = "";
      dirty = {};
      if (!d.rows.length) { rows.appendChild(el("p", "tr-note", M.no_rows)); }
      d.rows.forEach(function (r) {
        var row = el("div", "tr-row"), left = el("div"), area = el("textarea", "tr-inp"), right = el("div");
        left.appendChild(el("span", "tr-key", r.key));
        left.appendChild(el("p", "", r.source));
        area.value = r.text; area.rows = 2; area.setAttribute("aria-label", r.key);
        var st = badge(r.state, M["st_" + r.state]);
        area.addEventListener("input", function () {
          if (area.value.trim() !== r.text.trim()) { dirty[r.key] = area; area.classList.add("dirty"); st.className = "tr-badge unsent"; st.textContent = M.st_unsent; }
          else { delete dirty[r.key]; area.classList.remove("dirty"); st.className = "tr-badge " + r.state; st.textContent = M["st_" + r.state]; }
          refreshSave();
        });
        right.appendChild(st);
        row.appendChild(left); row.appendChild(area); row.appendChild(right);
        rows.appendChild(row);
      });
      refreshSave();
    }
    function loadRows() {
      if (!src.value || !tgt.value || !file.value) { return; }
      var q = "tree=" + encodeURIComponent(tree.value) + "&file=" + encodeURIComponent(file.value) + "&target=" + tgt.value + "&source=" + src.value + "&filter=" + flt.value;
      api("/api/editor?" + q).then(render, function (e) { say(msg, errText(e), true); });
    }
    function langChanged() { syncLangs(); say(msg, ""); loadRows(); }
    saveBtn.addEventListener("click", function () {
      var items = Object.keys(dirty).map(function (k) { return { key: k, text: dirty[k].value }; });
      api("/api/editor/save", { tree: tree.value, file: file.value, target: tgt.value, items: items }).then(function (d) {
        say(msg, d.applied ? fmt(M.saved_applied, { n: d.applied }) : fmt(M.saved_proposed, { n: d.proposed }));
        loadRows();
      }, function (e) { say(msg, errText(e), true); });
    });
    src.addEventListener("change", langChanged);
    tgt.addEventListener("change", langChanged);
    tree.addEventListener("change", function () { fillFiles(); loadRows(); });
    file.addEventListener("change", loadRows);
    flt.addEventListener("change", loadRows);
    api("/api/editor/meta").then(function (d) {
      meta = d;
      if (!d.targets.length) { empty.hidden = false; return; }
      editor.hidden = false;
      d.trees.forEach(function (t) { tree.appendChild(option(t, t + "/lang")); });
      fillFiles();
      fillLangs(tgt, d.targets, "", "");
      fillLangs(src, d.sources, tgt.value, "en");
      syncLangs();
      loadRows();
    }, function (e) { say(msg, errText(e), true); });
  }

  /* ── Validation ────────────────────────────────────────────────── */
  function pageReview() {
    var list = $("tr-list"), all = $("tr-approve-all"), msg = $("tr-msg");
    function decide(id, action) {
      api("/api/review/" + id, { action: action }).then(load, function (e) { say(msg, errText(e), true); });
    }
    function load() {
      api("/api/review").then(function (d) {
        list.textContent = "";
        all.hidden = !d.proposals.length;
        if (!d.proposals.length) { list.appendChild(el("p", "tr-note", M.empty)); }
        d.proposals.forEach(function (p) {
          var row = el("div", "tr-line"), body = el("div", "grow"), head = el("div");
          head.appendChild(el("span", "tr-key", p.tree + "/" + p.file + " · " + p.key + " · " + p.lang_name));
          head.appendChild(document.createTextNode(" "));
          head.appendChild(el("span", "tr-note", fmt(M.by_user, { pseudo: p.pseudo })));
          body.appendChild(head);
          body.appendChild(el("p", "tr-note", "EN: " + p.en));
          body.appendChild(el("p", "tr-note", M.current));
          body.appendChild(el("p", "tr-old", p.old_text || "—"));
          body.appendChild(el("p", "tr-note", M.proposed));
          body.appendChild(el("p", "", p.text));
          if (p.stale) { body.appendChild(badge("review", M.stale)); }
          row.appendChild(body);
          row.appendChild(button(M.approve, "primary", function () { decide(p.id, "approve"); }));
          row.appendChild(button(M.reject, "", function () { decide(p.id, "reject"); }));
          list.appendChild(row);
        });
      }, function (e) { say(msg, errText(e), true); });
    }
    all.addEventListener("click", function () { api("/api/review/all", {}).then(load, function (e) { say(msg, errText(e), true); }); });
    load();
  }

  /* ── Drapeaux ──────────────────────────────────────────────────── */
  function flagLine(f, onRevoke, withName) {
    var row = el("div", "tr-line"), body = el("div", "grow");
    if (withName) { body.appendChild(el("b", "", f.pseudo)); body.appendChild(el("br")); }
    body.appendChild(el("span", "tr-mono", f.lang === "*" ? M.all_langs : (f.lang_name || f.lang) + " (" + f.lang + ")"));
    body.appendChild(document.createTextNode(" "));
    body.appendChild(el("span", "tr-note", f.expires ? fmt(M.expires_on, { date: day(f.expires) }) : M.no_expiry));
    row.appendChild(body);
    row.appendChild(button(M.revoke, "", onRevoke));
    return row;
  }
  function pageFlags() {
    var list = $("tr-list"), msg = $("tr-msg"), q = $("tr-user"), pick = $("tr-userpick"), lang = $("tr-flaglang"), exp = $("tr-exp"), noexp = $("tr-noexp");
    var timer = null;
    function load() {
      api("/api/flags").then(function (d) {
        var cur = lang.value;
        lang.textContent = "";
        lang.appendChild(option("*", M.all_langs));
        d.langs.forEach(function (l) { lang.appendChild(option(l.code, l.name + " (" + l.code + ")")); });
        if (cur) { lang.value = cur; }
        list.textContent = "";
        if (!d.flags.length) { list.appendChild(el("p", "tr-note", M.none)); }
        d.flags.forEach(function (f) {
          var name = d.langs.filter(function (l) { return l.code === f.lang; })[0];
          f.lang_name = name ? name.name : "";
          list.appendChild(flagLine(f, function () {
            api("/api/flags/" + f.id + "/revoke", {}).then(function () { say(msg, M.revoked); load(); }, function (e) { say(msg, errText(e), true); });
          }, true));
        });
      }, function (e) { say(msg, errText(e), true); });
    }
    q.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        if (q.value.trim().length < 2) { pick.hidden = true; return; }
        api("/api/users?q=" + encodeURIComponent(q.value.trim())).then(function (d) {
          pick.textContent = "";
          pick.appendChild(option("", d.users.length ? M.pick_user : M.no_user));
          d.users.forEach(function (u) { pick.appendChild(option(u.id, u.pseudo)); });
          pick.hidden = false;
        }, function (e) { say(msg, errText(e), true); });
      }, 300);
    });
    noexp.addEventListener("change", function () { exp.disabled = noexp.checked; });
    exp.disabled = true;
    $("tr-grant").addEventListener("click", function () {
      var opt = pick.options[pick.selectedIndex];
      if (pick.hidden || !pick.value) { say(msg, M.err_user, true); return; }
      api("/api/flags", { user_id: Number(pick.value), pseudo: opt.textContent, lang: lang.value, expires: noexp.checked ? "" : exp.value }).then(function () {
        say(msg, M.granted); load();
      }, function (e) { say(msg, errText(e), true); });
    });
    load();
  }
  function pageMe() {
    var list = $("tr-list"), msg = $("tr-msg");
    function load() {
      api("/api/me/flags").then(function (d) {
        list.textContent = "";
        if (!d.flags.length) { list.appendChild(el("p", "tr-note", M.none)); }
        d.flags.forEach(function (f) {
          list.appendChild(flagLine(f, function () {
            api("/api/flags/" + f.id + "/revoke", {}).then(function () { say(msg, M.revoked); load(); }, function (e) { say(msg, errText(e), true); });
          }, false));
        });
      }, function (e) { say(msg, errText(e), true); });
    }
    load();
  }

  var pages = { auto: pageAuto, manual: pageManual, review: pageReview, flags: pageFlags, me: pageMe };
  if (pages[root.dataset.page]) { pages[root.dataset.page](); }
})();
