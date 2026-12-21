(function () {
  "use strict";
  var root = document.getElementById("ann");
  if (!root) { return; }
  var S = JSON.parse(root.dataset.strings), CSRF = root.dataset.csrf;
  var MEMBER = root.dataset.member === "1", MANAGE = root.dataset.manage === "1", STAFF = root.dataset.answers === "1";
  var LANG = document.documentElement.lang || "en";
  var st = { sig: "", skew: 0, data: null, open: {}, list: {} };
  var flashTimer = 0;

  // ── Outils ──────────────────────────────────────────────────────────
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function btn(cls, text, fn) { var b = el("button", cls, text); b.type = "button"; if (fn) { b.addEventListener("click", fn); } return b; }
  function fmt(tpl, v) { return String(tpl).replace(/\{(\w+)\}/g, function (m, k) { return v[k] != null ? v[k] : m; }); }
  function clear(n) { while (n.firstChild) { n.removeChild(n.firstChild); } }
  function plural(one, other, n) { return fmt(n === 1 ? one : other, { n: n }); }
  function nowTs() { return Date.now() / 1000 + st.skew; }
  function when(ts) { return new Date(ts * 1000).toLocaleDateString(LANG, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); }
  function left(ts) {
    var s = ts - nowTs();
    if (s < 3600) { return S.exp_soon; }
    if (s < 86400) { return fmt(S.exp_h, { n: Math.floor(s / 3600) }); }
    var d = Math.ceil(s / 86400);
    return d === 1 ? S.exp_d1 : fmt(S.exp_dn, { n: d });
  }
  function status(p) {                                          // en cours : temps restant ; terminée : quand et comment
    if (p.state === "active") { return left(p.expires); }
    return fmt(p.state === "removed" ? S.st_removed : S.st_expired, { date: when(p.ended_at) });
  }
  var msgEl = el("p", "ann-msg"), itemsEl = el("div", "ann-items"), adminEl = el("div", "ann-admin"), endedEl = el("div", "ann-ended");
  msgEl.setAttribute("role", "status"); msgEl.hidden = true;
  root.appendChild(msgEl); root.appendChild(itemsEl);
  if (MANAGE) { root.appendChild(adminEl); }
  if (STAFF) { root.appendChild(endedEl); }
  function flash(text, err) {
    msgEl.textContent = text; msgEl.className = "ann-msg" + (err ? " err" : ""); msgEl.hidden = false;
    clearTimeout(flashTimer); flashTimer = setTimeout(function () { msgEl.hidden = true; }, 4500);
  }
  function fail(e) { flash(S.err[e && e.message] || S.err.generic, true); }
  function api(path, body) {
    var init = { credentials: "same-origin", cache: "no-store", headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF } };
    if (body !== undefined) { init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    return fetch(path, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (d) {
        if (r.status === 401) { location.reload(); throw new Error("session"); }
        if (!r.ok) { throw new Error((d && d.error) || "generic"); }
        return d;
      });
    });
  }
  function editing() {
    var a = document.activeElement;
    return !!a && root.contains(a) && (a.tagName === "TEXTAREA" || a.tagName === "INPUT");
  }

  // ── Éléments communs ────────────────────────────────────────────────
  function head(p, extra) {
    var h = el("div", "ann-head");
    h.appendChild(el("span", "ann-badge", S.kind[p.kind]));
    if (extra) { h.appendChild(extra); }
    return h;
  }
  function removeBtn(p) {                                       // en cours : Retirer ; terminée : Supprimer pour de bon
    if (!MANAGE) { return null; }
    if (p.state !== "active") {
      return btn("btn ghost ann-small", S.delete, function () {
        if (!window.confirm(fmt(S.confirm_delete_post, { title: p.title }))) { return; }
        api("api/posts/" + p.id + "/delete", {}).then(function () { flash(S.deleted_post); return load(true); }).catch(fail);
      });
    }
    return btn("btn ghost ann-small", S.remove, function () {
      if (!window.confirm(fmt(S.confirm_remove, { title: p.title }))) { return; }
      api("api/posts/" + p.id + "/remove", {}).then(function () { flash(S.removed); return load(true); }).catch(fail);
    });
  }
  function answersBlock(p) {                                   // réponses d'une question : staff seulement
    var box = el("div"), n = p.answers || 0;
    var open = !!st.open[p.id];
    box.appendChild(btn("btn ghost ann-small", open ? S.hide_answers : fmt(S.show_answers, { n: n }), function () {
      st.open[p.id] = !open;
      if (!open) { loadAnswers(p.id); } else { render(); }
    }));
    if (open) {
      var list = el("div", "ann-answers"), rows = st.list[p.id];
      if (!MANAGE) { list.appendChild(el("p", "ann-foot", S.readonly_note)); }
      if (!rows) { list.appendChild(el("p", "ann-foot", S.loading)); }
      else if (!rows.length) { list.appendChild(el("p", "ann-foot", S.no_answers)); }
      else {
        rows.forEach(function (a) {
          var row = el("div", "ann-ans"), top = el("div", "ann-ans-top");
          top.appendChild(el("strong", "", a.pseudo + " · " + when(a.created)));
          if (MANAGE) {
            top.appendChild(btn("btn ghost ann-small", S.delete, function () {
              if (!window.confirm(S.confirm_delete)) { return; }
              api("api/answers/" + a.id + "/delete", {}).then(function () { flash(S.deleted); return loadAnswers(p.id).then(function () { return load(true); }); }).catch(fail);
            }));
          }
          row.appendChild(top); row.appendChild(el("p", "ann-body", a.body)); list.appendChild(row);
        });
      }
      box.appendChild(list);
    }
    return box;
  }
  function loadAnswers(pid) {
    return api("api/posts/" + pid + "/answers").then(function (d) { st.list[pid] = d.answers; render(); }).catch(fail);
  }

  // ── Les trois types ─────────────────────────────────────────────────
  function announcement(p) {
    var s = el("section", "ann-strip");
    s.appendChild(el("span", "ann-badge", S.kind.announcement));
    var t = el("div", "ann-text"); t.appendChild(el("strong", "", p.title));
    if (p.body) { t.appendChild(el("p", "ann-body", p.body)); }
    s.appendChild(t); s.appendChild(el("span", "ann-foot", status(p)));
    var rm = removeBtn(p); if (rm) { s.appendChild(rm); }
    return s;
  }
  function poll(p) {
    var c = el("section", "ann-card"), voted = p.mine != null, canVote = MEMBER && !voted && p.state === "active";
    c.appendChild(head(p, removeBtn(p)));
    c.appendChild(el("h2", "", p.title));
    if (p.body) { c.appendChild(el("p", "ann-body", p.body)); }
    p.options.forEach(function (o) {
      if (canVote) {
        c.appendChild(btn("ann-opt", o.label, function () {
          api("api/posts/" + p.id + "/vote", { option: o.id }).then(function () { flash(S.voted); return load(true); }).catch(fail);
        }));
        return;
      }
      var pct = p.total ? Math.round(100 * o.votes / p.total) : 0, row = el("div", "ann-opt" + (o.id === p.mine ? " on" : ""));
      var bar = el("i"); bar.style.width = pct + "%"; row.appendChild(bar);
      row.appendChild(el("span", "", o.label + (o.id === p.mine ? " · " + S.your_vote : "")));
      row.appendChild(el("b", "", pct + " %"));
      c.appendChild(row);
    });
    if (canVote) { c.appendChild(el("p", "ann-foot", S.vote_hint)); }
    else if (!MEMBER && p.state === "active") { c.appendChild(el("p", "ann-foot", S.guest_vote)); }
    c.appendChild(el("p", "ann-foot", plural(S.votes_one, S.votes_other, p.total) + " · " + status(p)));
    return c;
  }
  function question(p) {
    var c = el("section", "ann-card");
    c.appendChild(head(p, removeBtn(p)));
    c.appendChild(el("h2", "", p.title));
    if (p.body) { c.appendChild(el("p", "ann-body", p.body)); }
    if (p.state === "active") {
      if (!MEMBER) { c.appendChild(el("p", "ann-foot", S.guest_answer)); }
      else if (p.answered) { c.appendChild(Zevyk.prepend(el("p", "ann-ok", S.answered), Zevyk.icon("check"))); }
      else {
        var lbl = el("label", "ann-lbl", S.answer_lbl), ta = el("textarea", "ann-inp");
        ta.maxLength = 500; ta.rows = 3; ta.placeholder = S.answer_ph; lbl.appendChild(ta); c.appendChild(lbl);
        var send = btn("btn", S.send, function () {
          send.disabled = true;
          api("api/posts/" + p.id + "/answer", { body: ta.value }).then(function () { flash(S.sent); return load(true); }).catch(function (e) { send.disabled = false; fail(e); });
        });
        c.appendChild(send);
      }
    }
    c.appendChild(el("p", "ann-foot", status(p)));
    if (STAFF) { c.appendChild(answersBlock(p)); }
    return c;
  }

  // ── Affichage ───────────────────────────────────────────────────────
  function render() {
    var d = st.data; if (!d) { return; }
    clear(itemsEl); clear(endedEl);
    var cards = [];
    d.items.forEach(function (p) {
      if (p.kind === "announcement") { itemsEl.appendChild(announcement(p)); } else { cards.push(p); }
    });
    if (cards.length) {
      var grid = el("div", "ann-cols");
      cards.forEach(function (p) { grid.appendChild(p.kind === "poll" ? poll(p) : question(p)); });
      itemsEl.appendChild(grid);
    }
    if (STAFF && d.ended.length) {                              // terminées : mêmes cartes, résultats compris
      var det = el("details", "ann-ended-box"), list = el("div", "ann-ended-list");
      det.appendChild(el("summary", "", fmt(S.ended, { n: d.ended.length })));
      d.ended.forEach(function (p) { list.appendChild(p.kind === "announcement" ? announcement(p) : (p.kind === "poll" ? poll(p) : question(p))); });
      det.appendChild(list);
      det.open = !!st.endedOpen;
      det.addEventListener("toggle", function () { st.endedOpen = det.open; });
      endedEl.appendChild(det);
    }
  }
  function load(force) {
    return api("api/feed").then(function (d) {
      st.skew = d.now - Date.now() / 1000;
      var sig = JSON.stringify([d.items, d.ended]);
      if (!force && (sig === st.sig || editing())) { return; }
      st.sig = sig; st.data = d; render();
    }).catch(function () { /* hors ligne : on garde l'affichage actuel */ });
  }

  // ── Création (admin et owner) ───────────────────────────────────────
  function composer() {
    var c = { kind: "poll", days: 7, custom: false }, kinds = ["announcement", "poll", "question"], DAYS = [1, 3, 7, 30];
    var add = btn("ann-add", S.add);
    add.setAttribute("aria-expanded", "false");
    var form = el("div", "ann-card ann-form"); form.hidden = true;
    form.appendChild(el("h2", "", S.new_title));
    var tabs = el("div", "ann-tabs"), tabBtns = {};
    kinds.forEach(function (k) {
      tabBtns[k] = btn("ann-tab", S.kind[k], function () { c.kind = k; sync(); });
      tabs.appendChild(tabBtns[k]);
    });
    form.appendChild(tabs);
    var titleLbl = el("label", "ann-lbl"), titleTxt = document.createTextNode(""), titleInp = el("input", "ann-inp"); titleInp.maxLength = 120; titleLbl.appendChild(titleTxt); titleLbl.appendChild(titleInp); form.appendChild(titleLbl);
    var bodyLbl = el("label", "ann-lbl", S.lbl_text), bodyInp = el("textarea", "ann-inp"); bodyInp.maxLength = 1000; bodyLbl.appendChild(bodyInp); form.appendChild(bodyLbl);
    var optBox = el("div", "ann-form"), optInps = [];
    function addOption() {
      if (optInps.length >= 8) { return; }
      var l = el("label", "ann-lbl", fmt(S.lbl_option, { n: optInps.length + 1 })), i = el("input", "ann-inp"); i.maxLength = 80;
      l.appendChild(i); optInps.push(i); optBox.insertBefore(l, addOpt);
    }
    var addOpt = btn("btn ghost ann-small", S.add_option, addOption); addOpt.style.alignSelf = "flex-start";
    optBox.appendChild(addOpt); addOption(); addOption(); form.appendChild(optBox);
    form.appendChild(el("span", "ann-lbl", S.lbl_expiry));
    var chips = el("div", "ann-chips"), chipBtns = {}, dateInp = el("input", "ann-inp"); dateInp.type = "date"; dateInp.hidden = true; dateInp.setAttribute("aria-label", S.d_custom);
    DAYS.forEach(function (n) { chipBtns[n] = btn("ann-chip", S["d" + n], function () { c.days = n; c.custom = false; sync(); }); chips.appendChild(chipBtns[n]); });
    chipBtns.custom = btn("ann-chip", S.d_custom, function () { c.custom = true; sync(); if (!dateInp.hidden) { dateInp.focus(); } }); chips.appendChild(chipBtns.custom);
    form.appendChild(chips); form.appendChild(dateInp);
    var acts = el("div", "ann-acts");
    acts.appendChild(btn("btn", S.publish, submit)); acts.appendChild(btn("btn ghost", S.cancel, close)); form.appendChild(acts);
    function sync() {
      kinds.forEach(function (k) { tabBtns[k].setAttribute("aria-pressed", k === c.kind ? "true" : "false"); });
      titleTxt.nodeValue = c.kind === "announcement" ? S.lbl_title : S.lbl_question;
      optBox.hidden = c.kind !== "poll";
      DAYS.forEach(function (n) { chipBtns[n].setAttribute("aria-pressed", !c.custom && c.days === n ? "true" : "false"); });
      chipBtns.custom.setAttribute("aria-pressed", c.custom ? "true" : "false");
      dateInp.hidden = !c.custom;
    }
    function close() { form.hidden = true; add.setAttribute("aria-expanded", "false"); }
    function reset() {
      titleInp.value = ""; bodyInp.value = ""; dateInp.value = "";
      optInps.forEach(function (i, n) { if (n < 2) { i.value = ""; } else { i.parentNode.remove(); } });
      optInps.length = 2; c.days = 7; c.custom = false; sync();
    }
    function submit() {
      var p = { kind: c.kind, title: titleInp.value, body: bodyInp.value };
      if (c.kind === "poll") { p.options = optInps.map(function (i) { return i.value; }); }
      if (c.custom) {
        if (!dateInp.value) { flash(S.err.bad_expiry, true); return; }
        p.until = new Date(dateInp.value + "T23:59:00").getTime() / 1000;
      } else { p.days = c.days; }
      api("api/posts", p).then(function () { flash(S.published); reset(); close(); return load(true); }).catch(fail);
    }
    add.addEventListener("click", function () {
      form.hidden = !form.hidden; add.setAttribute("aria-expanded", form.hidden ? "false" : "true");
      if (!form.hidden) { titleInp.focus(); }
    });
    adminEl.appendChild(form); adminEl.appendChild(add); sync();
  }

  if (MANAGE) { composer(); }
  load(true);
  setInterval(function () { if (document.visibilityState === "visible") { load(false); } }, 60000);
}());
