(function () {
  "use strict";
  var root = document.getElementById("sp");
  if (!root) { return; }
  var S = JSON.parse(root.dataset.strings), CSRF = root.dataset.csrf;
  var STAFF = root.dataset.staff === "1", ADMIN = root.dataset.admin === "1", BANNED = root.dataset.banned === "1", OWNER = root.dataset.owner === "1";
  var LANG = document.documentElement.lang || "en";
  var listEl = document.getElementById("sp-list"), paneEl = document.getElementById("sp-pane"), gridEl = document.getElementById("sp-grid");
  var msgEl = document.getElementById("sp-msg"), newBtn = document.getElementById("sp-new");
  var st = { filter: "all", q: "", tickets: [], checked: {}, sel: 0, mode: "", last: 0, sig: "", t: null, first: true };
  var P = null, flashTimer = 0;

  // ── Outils ──────────────────────────────────────────────────────────
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function fmt(tpl, v) { return String(tpl).replace(/\{(\w+)\}/g, function (m, k) { return v[k] != null ? v[k] : m; }); }
  function clear(n) { while (n.firstChild) { n.removeChild(n.firstChild); } }
  function when(ts) {
    var d = new Date(ts * 1000), hm = d.toLocaleTimeString(LANG, { hour: "2-digit", minute: "2-digit" });
    if (d.toDateString() === new Date().toDateString()) { return hm; }
    return d.toLocaleDateString(LANG, { day: "numeric", month: "short" }) + " " + hm;
  }
  function flash(text, err) {
    msgEl.textContent = text; msgEl.className = "sp-msg" + (err ? " err" : ""); msgEl.hidden = false;
    clearTimeout(flashTimer); flashTimer = setTimeout(function () { msgEl.hidden = true; }, 4500);
  }
  var inflight = 0, busyEl = null;
  function busy(on) {                                           // barre de progression : l'écriture sur la clé USB peut prendre un moment
    inflight += on ? 1 : -1;
    if (inflight > 0 && !busyEl) { busyEl = el("div", "sp-busy"); busyEl.setAttribute("aria-hidden", "true"); document.body.appendChild(busyEl); }
    if (inflight <= 0 && busyEl) { busyEl.remove(); busyEl = null; inflight = 0; }
  }
  function api(path, body) {
    if (body !== undefined) { busy(true); }
    var init = { credentials: "same-origin", cache: "no-store", headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF } };
    if (body !== undefined) { init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    var p = fetch(path, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (d) {
        if (r.status === 401) { location.reload(); throw new Error("session"); }
        if (!r.ok) { throw new Error((d && d.error) || "generic"); }
        return d;
      });
    });
    if (body !== undefined) { p.then(function () { busy(false); }, function () { busy(false); }); }
    return p;
  }
  function fail(e) { if (e && e.message === "session") { return; } flash((e && S.err[e.message]) || S.err.generic, true); }
  function statusKey(t) { return t.status === "resolved" && t.outcome === "refused" ? "refused" : t.status; }
  function stBadge(t) { var k = statusKey(t); return el("span", "sp-st sp-st-" + k, S.status[k]); }
  function roleBadge(role) { return el("span", "badge sp-role-" + role, S.roles[role] || role); }
  function setGrid() { gridEl.classList.toggle("has-sel", !!(st.sel || st.mode === "new")); }

  // ── Liste ───────────────────────────────────────────────────────────
  function stateText(t) {
    if (t.status === "resolved") { return when(t.updated); }
    if (t.mine) { return S.mine; }
    if (t.close_req && STAFF) { return S.close_flag; }
    if (t.assignee) { return fmt(S.taken_by, { name: t.assignee.pseudo }) + (STAFF ? " · " + S.readonly : ""); }
    if (STAFF) { return t.restricted && !ADMIN ? S.admin_only : S.not_taken; }
    return when(t.updated);
  }
  function renderList() {
    clear(listEl);
    if (!st.tickets.length) { listEl.appendChild(el("div", "sp-empty", S.empty_list)); return; }
    st.tickets.forEach(function (t) {
      var b = el("button", "sp-row" + (st.mode === "view" && t.id === st.sel ? " sel" : "")); b.type = "button";
      var left = el("span"), small = el("small", null, (STAFF ? t.owner.pseudo + " · " : "") + S.cat[t.category]);
      left.appendChild(el("b", null, t.subject));
      if (t.target) { small.appendChild(Zevyk.icon("forward", "ic-sep")); small.appendChild(document.createTextNode(t.target)); }
      small.appendChild(document.createTextNode(" · " + stateText(t)));
      left.appendChild(small);
      b.appendChild(left);
      if (STAFF && t.restricted && !ADMIN && t.status !== "resolved") { b.appendChild(el("span", "badge sp-role-admin", S.roles.admin)); } else { b.appendChild(stBadge(t)); }
      b.addEventListener("click", function () { openTicket(t.id); });
      if (!ADMIN) { listEl.appendChild(b); return; }
      var w = el("div", "sp-rowwrap"), cb = el("input"); cb.type = "checkbox"; cb.checked = !!st.checked[t.id];
      cb.setAttribute("aria-label", fmt(S.select_row, { name: t.subject }));
      cb.addEventListener("change", function () { if (cb.checked) { st.checked[t.id] = 1; } else { delete st.checked[t.id]; } renderBulk(); });
      w.appendChild(cb); w.appendChild(b); listEl.appendChild(w);
    });
  }

  // ── Sélection multiple et archives (admin) ───────────────────────────
  var bulkEl = document.getElementById("sp-bulk");
  function checkedIds() { return Object.keys(st.checked).map(function (k) { return parseInt(k, 10); }); }
  function bulkDone(d) {
    flash(fmt(S.bulk_done, { n: d.n })); st.checked = {};
    if (st.sel && st.mode === "view") { refresh(); } else { loadList(true); }
    renderBulk();
  }
  function bulkDo(action, conf) {
    var ids = checkedIds(); if (!ids.length) { return; }
    if (!window.confirm(fmt(conf, { n: ids.length }))) { return; }
    api("api/tickets/bulk", { action: action, ids: ids }).then(bulkDone).catch(fail);
  }
  function renderBulk() {
    if (!bulkEl) { return; }
    clear(bulkEl);
    var n = checkedIds().length, archived = st.filter === "archived";
    var all = el("button", "btn ghost small", S.select_all); all.type = "button";
    all.addEventListener("click", function () { st.tickets.forEach(function (t) { st.checked[t.id] = 1; }); renderList(); renderBulk(); });
    bulkEl.appendChild(all);
    bulkEl.appendChild(el("span", "muted", fmt(S.bulk_selected, { n: n })));
    if (archived) {
      var r = button(S.bulk_restore, "btn ghost small", function () { bulkDo("restore", S.bulk_restore + " ({n})"); }); r.disabled = !n; bulkEl.appendChild(r);
      if (OWNER) { var x = button(S.bulk_destroy, "btn danger small", function () { bulkDo("destroy", S.bulk_confirm_destroy); }); x.disabled = !n; bulkEl.appendChild(x); }
      return;
    }
    var d = button(S.bulk_delete, "btn danger small", function () { bulkDo("delete", S.bulk_confirm_delete); }); d.disabled = !n; bulkEl.appendChild(d);
    bulkEl.appendChild(el("span", "sp-sep"));
    var lab = el("label", "muted", S.purge_before), days = el("input", "sp-inp"); days.type = "number"; days.min = "1"; days.max = "3650"; days.value = "30";
    days.setAttribute("aria-label", S.purge_before);
    bulkEl.appendChild(lab); bulkEl.appendChild(days); bulkEl.appendChild(el("span", "muted", S.purge_after));
    bulkEl.appendChild(button(S.purge_btn, "btn ghost small", function () {
      var v = parseInt(days.value, 10); if (!(v >= 1)) { return; }
      if (!window.confirm(fmt(S.purge_confirm, { days: v }))) { return; }
      api("api/tickets/archive-old", { days: v }).then(bulkDone).catch(fail);
    }));
  }
  function loadList(silent) {
    var qs = "api/tickets?filter=" + encodeURIComponent(st.filter) + "&q=" + encodeURIComponent(st.q);
    return api(qs).then(function (d) {
      st.tickets = d.tickets;
      var ids = {}; d.tickets.forEach(function (t) { ids[t.id] = 1; });
      Object.keys(st.checked).forEach(function (k) { if (!ids[k]) { delete st.checked[k]; } });
      renderList(); renderBulk();
      if (st.first) {
        st.first = false;
        if (BANNED) {                                   // ouvre la demande de déban en cours, sinon propose d'en faire une
          var ub = d.tickets.filter(function (t) { return t.category === "unban" && t.status !== "resolved"; })[0];
          if (ub) { openTicket(ub.id); } else { renderNew(); }
        } else { renderEmpty(); }
      }
    }).catch(function (e) { if (!silent) { fail(e); } });
  }

  // ── Volet de droite ─────────────────────────────────────────────────
  function stopThread() { P = null; st.t = null; st.last = 0; st.sig = ""; }
  function renderEmpty() { stopThread(); st.sel = 0; st.mode = ""; clear(paneEl); paneEl.appendChild(el("div", "sp-empty", S.select_hint)); setGrid(); renderList(); }
  function closePane() { if (BANNED) { return; } renderEmpty(); }
  function backBtn() {
    var b = Zevyk.prepend(el("button", "btn ghost small sp-back", Zevyk.plain(S.back)), Zevyk.icon("back")); b.type = "button";
    b.addEventListener("click", closePane); return b;
  }

  function renderNew() {
    stopThread(); st.sel = 0; st.mode = "new"; clear(paneEl);
    var f = el("div", "sp-form");
    var top = el("div", "sp-top"); top.appendChild(backBtn()); top.appendChild(el("h2", null, S.new_title)); f.appendChild(top);
    var cat = el("select"), subj = el("input", "sp-inp"), body = el("textarea", "sp-inp");
    cat.id = "sp-cat"; subj.id = "sp-subj"; body.id = "sp-body";
    (BANNED ? ["unban"] : ["account", "report", "bug", "suggestion", "other"]).forEach(function (c) { var o = el("option", null, S.cat[c]); o.value = c; cat.appendChild(o); });
    cat.disabled = BANNED;
    var tgt = el("input", "sp-inp"), tgtRow = el("div");
    tgt.id = "sp-target"; tgt.type = "text"; tgt.maxLength = 40; tgt.placeholder = S.target_ph; tgt.autocomplete = "off";
    tgtRow.hidden = true; tgtRow.appendChild(lbl(S.target, "sp-target")); tgtRow.appendChild(tgt);
    cat.addEventListener("change", function () { tgtRow.hidden = cat.value !== "report"; });
    subj.type = "text"; subj.maxLength = 120; subj.placeholder = S.subject_ph; subj.autocomplete = "off";
    body.rows = 6; body.maxLength = 4000; body.placeholder = S.message_ph;
    function lbl(text, id) { var l = el("label", "sp-lbl", text); l.htmlFor = id; return l; }
    f.appendChild(lbl(S.category, "sp-cat")); f.appendChild(cat); f.appendChild(tgtRow);
    if (!BANNED) { f.appendChild(lbl(S.subject, "sp-subj")); f.appendChild(subj); }
    f.appendChild(lbl(S.message, "sp-body")); f.appendChild(body);
    var acts = el("div", "sp-acts"), go = el("button", "btn", S.send); go.type = "button";
    go.addEventListener("click", function () {
      go.disabled = true; go.textContent = S.sending;
      api("api/tickets", { category: cat.value, subject: subj.value, body: body.value, target: cat.value === "report" ? tgt.value : "" }).then(function (d) {
        flash(S.created); return loadList(true).then(function () { openTicket(d.id); });
      }).catch(fail).then(function () { go.disabled = false; go.textContent = S.send; });
    });
    acts.appendChild(go); f.appendChild(acts); paneEl.appendChild(f); setGrid(); renderList();
    if (!BANNED) { subj.focus(); } else { body.focus(); }
  }

  function renderMsg(m) {
    if (m.kind === "event") {
      return el("div", "sp-event", fmt(S.ev[m.body] || m.body, { pseudo: m.pseudo, to: m.extra }) + " · " + when(m.created));
    }
    var box = el("div", m.kind === "note" ? "sp-note" : "sp-msgbox" + (m.mine ? " me" : "")), hd = el("div", "sp-hd");
    if (m.kind === "note") { hd.appendChild(el("span", null, S.note_label)); }
    hd.appendChild(el("b", null, m.pseudo)); hd.appendChild(roleBadge(m.role));
    var tm = el("time", null, when(m.created)); tm.dateTime = new Date(m.created * 1000).toISOString(); hd.appendChild(tm);
    box.appendChild(hd); box.appendChild(el("div", "sp-text", m.body));
    return box;
  }
  function appendMessages(list) {
    if (!list.length || !P) { return; }
    var th = P.thread, firstLoad = th.childNodes.length === 0, near = th.scrollHeight - th.scrollTop - th.clientHeight < 80;
    list.forEach(function (m) { th.appendChild(renderMsg(m)); if (m.id > st.last) { st.last = m.id; } });
    if (near || firstLoad) { th.scrollTop = th.scrollHeight; }
  }

  function openTicket(id) {
    stopThread(); st.sel = id; st.mode = "view"; clear(paneEl);
    var top = el("div", "sp-top"), thread = el("div", "sp-thread");
    thread.setAttribute("role", "log"); thread.setAttribute("aria-live", "polite");
    var hint = el("p", "sp-hint"), reply = el("textarea", "sp-inp"), acts = el("div", "sp-acts"), tr = el("div", "sp-transfer");
    var noteBox = el("div", "sp-notebox"), note = el("input", "sp-inp grow");
    reply.rows = 3; reply.maxLength = 4000; reply.placeholder = S.reply_ph; reply.setAttribute("aria-label", S.reply_ph);
    note.type = "text"; note.maxLength = 4000; note.placeholder = S.note_ph; note.setAttribute("aria-label", S.note_ph); note.autocomplete = "off";
    var noteBtn = el("button", "btn ghost small", S.note_add); noteBtn.type = "button"; noteBox.appendChild(note); noteBox.appendChild(noteBtn);
    tr.hidden = true; noteBox.hidden = true;
    [top, thread, hint, reply, acts, tr, noteBox].forEach(function (n) { paneEl.appendChild(n); });
    P = { id: id, top: top, thread: thread, hint: hint, reply: reply, acts: acts, tr: tr, noteBox: noteBox, note: note };
    reply.addEventListener("keydown", function (e) { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { send(); } });
    function addNote() {
      var v = note.value.trim(); if (!v) { return; }
      noteBtn.disabled = true;
      api("api/tickets/" + id + "/notes", { body: v }).then(function () { note.value = ""; flash(S.note_saved); return loadTicket(); }).catch(fail).then(function () { noteBtn.disabled = false; });
    }
    noteBtn.addEventListener("click", addNote);
    note.addEventListener("keydown", function (e) { if (e.key === "Enter") { addNote(); } });
    setGrid(); renderList(); loadTicket();
  }

  function send() {
    if (!P) { return; }
    var v = P.reply.value.trim(); if (!v) { return; }
    var id = P.id, thread = P.thread; P.reply.disabled = true;
    var tmp = el("div", "sp-msgbox me pending"), hd = el("div", "sp-hd", S.sending);      // affichée aussitôt, remplacée par le vrai message
    tmp.appendChild(hd); tmp.appendChild(el("div", "sp-text", v)); thread.appendChild(tmp); thread.scrollTop = thread.scrollHeight;
    P.reply.value = "";
    api("api/tickets/" + id + "/messages", { body: v }).then(function () { tmp.remove(); return refresh(); }).catch(function (e) {
      tmp.remove(); if (P && P.id === id) { P.reply.value = v; } fail(e);
    }).then(function () { if (P && P.id === id) { P.reply.disabled = !(st.t && st.t.can.reply); } });
  }
  function act(name, body, conf) {
    if (conf && !window.confirm(conf)) { return; }
    var id = st.sel;
    api("api/tickets/" + id + "/" + name, body || {}).then(function () { return refresh(); }).catch(function (e) { fail(e); refresh(); });
  }
  function gone(name, conf) {                                  // supprimer / détruire : la demande disparaît de l'écran
    if (!window.confirm(conf)) { return; }
    var id = st.sel;
    api("api/tickets/" + id + "/" + name, {}).then(function () {
      flash(S.deleted);
      return loadList(true).then(function () { if (BANNED) { renderNew(); } else { renderEmpty(); } });
    }).catch(function (e) { fail(e); refresh(); });
  }
  function button(text, cls, fn) { var b = el("button", cls, text); b.type = "button"; b.addEventListener("click", fn); return b; }

  function renderTop() {
    var t = st.t; if (!P || !t) { return; }
    clear(P.top);
    P.top.appendChild(backBtn()); P.top.appendChild(el("h2", null, t.subject)); P.top.appendChild(el("span", "sp-tag", S.cat[t.category]));
    if (t.target) { P.top.appendChild(el("span", "sp-tag", fmt(S.about, { name: t.target }))); }
    if (t.restricted) { P.top.appendChild(el("span", "sp-tag", S.decision_admin)); }
    if (t.archived) { P.top.appendChild(el("span", "sp-tag", S.archived_tag)); }
    P.top.appendChild(stBadge(t));
    if (t.assignee) { P.top.appendChild(el("span", "muted", fmt(S.taken_by, { name: t.assignee.pseudo }))); }
    else if (STAFF && t.status !== "resolved") { P.top.appendChild(el("span", "muted", S.not_taken)); }
    if (STAFF) { P.top.appendChild(el("span", "muted", S.from + " " + t.owner.pseudo)); }
  }

  function renderActs() {
    var t = st.t; if (!P || !t) { return; }
    var can = t.can; clear(P.acts); P.tr.hidden = true; clear(P.tr);
    P.reply.disabled = !can.reply; P.reply.hidden = !can.reply && !(t.own);
    if (can.reply) { P.acts.appendChild(button(S.send, "btn small", send)); }
    if (can.take) { P.acts.appendChild(button(t.assignee ? S.takeover : S.take, "btn ghost small", function () { act("take"); })); }
    if (can.transfer) { P.acts.appendChild(button(S.release_btn, "btn ghost small", function () { toggleTransfer(); })); }
    if (can.resolve) { P.acts.appendChild(button(S.resolve_btn, "btn ghost small", function () { act("resolve"); })); }
    if (can.unban) { P.acts.appendChild(button(S.unban_btn, "btn ghost small", function () { act("unban", {}, S.confirm_unban); })); }
    if (can.refuse) { P.acts.appendChild(button(S.refuse_btn, "btn danger small", function () { act("refuse", {}, S.confirm_refuse); })); }
    if (can.ask_close) { P.acts.appendChild(button(S.close_btn, "btn ghost small", function () { act("ask-close", {}, S.confirm_close); })); }
    if (can.decline_close) { P.acts.appendChild(button(S.decline_close_btn, "btn ghost small", function () { act("decline-close"); })); }
    if (can.restore) { P.acts.appendChild(button(S.restore_btn, "btn ghost small", function () { act("restore"); })); }
    if (can.delete) { P.acts.appendChild(button(S.delete_btn, "btn danger small", function () { gone("delete", S.confirm_delete); })); }
    if (can.destroy) { P.acts.appendChild(button(S.destroy_btn, "btn danger small", function () { gone("destroy", S.confirm_destroy); })); }
    P.noteBox.hidden = !can.note;
    var h = "";
    if (!can.reply) {
      if (t.status === "resolved") { h = STAFF ? S.hint_resolved_staff : ""; }
      else if (STAFF && can.take) { h = S.hint_take; }
      else if (STAFF && t.restricted && !ADMIN) { h = S.hint_admin; }
      else if (STAFF && t.assignee && !t.mine) { h = fmt(S.hint_locked, { name: t.assignee.pseudo }); }
    } else if (t.status === "resolved" && t.own) { h = S.hint_resolved; }
    if (t.archived) { h = S.hint_archived; }
    else if (t.close_req && t.own) { h = S.hint_close_asked; }
    if (STAFF && t.own && !ADMIN) { h = S.own_note_hint; }
    P.hint.textContent = h; P.hint.hidden = !h;
  }

  function toggleTransfer() {
    var tr = P.tr, id = P.id;
    if (!tr.hidden) { tr.hidden = true; return; }
    clear(tr); tr.hidden = false;
    var sel = el("select"), q = el("option", null, Zevyk.plain(S.to_queue)); q.value = ""; sel.appendChild(q);
    sel.setAttribute("aria-label", S.transfer_title);
    tr.appendChild(el("strong", null, S.transfer_title)); tr.appendChild(sel);
    tr.appendChild(button(S.transfer_ok, "btn small", function () {
      var v = sel.value; tr.hidden = true;
      if (v === "") { act("release"); } else { act("transfer", { to: parseInt(v, 10) }); }
    }));
    tr.appendChild(button(S.cancel, "btn ghost small", function () { tr.hidden = true; }));
    api("api/staff?ticket=" + id).then(function (d) {
      d.staff.forEach(function (s) { var o = el("option", null, s.pseudo + " (" + (S.roles[s.role] || s.role) + ")"); o.value = String(s.id); sel.appendChild(o); });
      if (!d.staff.length) { tr.appendChild(el("p", "sp-hint", S.no_staff)); }
    }).catch(fail);
  }

  function loadTicket() {
    var id = st.sel; if (!id || st.mode !== "view") { return Promise.resolve(); }
    return api("api/tickets/" + id + "?after=" + st.last).then(function (d) {
      if (!P || P.id !== id) { return; }
      st.t = d.ticket; appendMessages(d.messages); renderTop();
      var sig = JSON.stringify([d.ticket.status, d.ticket.outcome, d.ticket.assignee && d.ticket.assignee.id, d.ticket.can]);
      if (sig !== st.sig) { st.sig = sig; renderActs(); }
    }).catch(function (e) { if (e.message === "not_found") { flash(S.err.not_found, true); closePane(); loadList(true); } else { fail(e); } });
  }
  function refresh() { return Promise.all([loadTicket(), loadList(true)]); }

  // ── Démarrage ───────────────────────────────────────────────────────
  if (newBtn) { newBtn.textContent = S["new"]; newBtn.addEventListener("click", renderNew); }
  var chips = document.getElementById("sp-chips");
  if (chips) {
    ["all", "open", "mine", "resolved", "admin"].concat(ADMIN ? ["archived"] : []).forEach(function (k) {
      var b = el("button", "sp-chip" + (k === "all" ? " on" : ""), S.filter[k]); b.type = "button";
      b.addEventListener("click", function () {
        st.filter = k; st.checked = {}; Array.prototype.forEach.call(chips.children, function (c) { c.classList.toggle("on", c === b); }); loadList();
      });
      chips.appendChild(b);
    });
    var qIn = document.getElementById("sp-q"), qT = 0;
    qIn.addEventListener("input", function () { clearTimeout(qT); qT = setTimeout(function () { st.q = qIn.value.trim(); loadList(); }, 300); });
  }
  var tick = 0;
  setInterval(function () {
    if (document.hidden) { return; }
    tick++; loadTicket(); if (tick % 2 === 0) { loadList(true); }
  }, 3000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { refresh(); } });
  loadList();
})();
