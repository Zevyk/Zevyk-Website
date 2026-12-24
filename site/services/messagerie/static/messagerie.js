(function () {
  "use strict";
  var root = document.getElementById("ms");
  if (!root) { return; }
  var S = JSON.parse(root.dataset.strings), CSRF = root.dataset.csrf, GUEST = root.dataset.guest === "1";
  var MOD = root.dataset.mod === "1", ADMIN = root.dataset.admin === "1";
  var LANG = document.documentElement.lang || "en";
  function $(id) { return document.getElementById("ms-" + id); }
  var st = { room: 0, rev: 0, data: null, msgs: {}, panel: false, editing: 0, reply: 0, staff: false, seq: 0, timer: 0 };

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function btn(text, fn, cls) { var b = el("button", cls || "btn ghost", text); b.type = "button"; b.onclick = fn; return b; }
  // Photo et pseudo ouvrent le profil (les invités n'ont pas accès aux profils). Sans photo visible : l'initiale.
  function who(uid, cls) {
    var e = el(GUEST ? "span" : "a", cls);
    if (!GUEST) {
      e.href = root.dataset.profile + uid;
      e.onclick = function (ev) { if (!ev.ctrlKey && !ev.metaKey) { ev.preventDefault(); profile(uid); } };
    }
    return e;
  }
  function avatar(uid, pseudo, version) {
    var a = who(uid, "av");
    a.textContent = (pseudo || "?").charAt(0).toUpperCase(); a.title = pseudo;
    if (version && !GUEST) {
      var img = el("img"); img.alt = ""; img.onerror = function () { img.remove(); };
      img.src = root.dataset.profile + "avatar/" + uid + "?v=" + version;
      a.appendChild(img);
    }
    return a;
  }
  // ── Fenêtres (profil, signalement, options) : pas de redirection ──
  function open(title, nodes, buttons) {
    var win = $("win"); win.textContent = "";
    if (title) { win.appendChild(el("h2", "", title)); }
    nodes.forEach(function (n) { win.appendChild(n); });
    var row = el("div", "ms-actions"); row.appendChild(btn(S.close, shut));
    (buttons || []).forEach(function (b) { row.appendChild(b); });
    win.appendChild(row);
    if (!win.open) { win.showModal(); }
  }
  function shut() { $("win").close(); }
  function profile(uid) {
    var url = root.dataset.profile + uid;
    fetch(url, { credentials: "same-origin" }).then(function (r) { return r.text(); }).then(function (html) {
      var doc = new DOMParser().parseFromString(html, "text/html"), card = doc.querySelector(".pf");
      if (!card) { throw new Error(); }
      var css = doc.querySelector('link[href*="profil.css"]');
      if (css && !document.querySelector('link[href*="profil.css"]')) {
        var link = el("link"); link.rel = "stylesheet"; link.href = css.getAttribute("href"); document.head.appendChild(link);
      }
      var note = doc.querySelector(".pf-note");
      open("", note ? [card, note] : [card]);
    }).catch(function () { location.href = url; });
  }
  // Liste des personnes avec recherche ; on envoie toujours l'identifiant, jamais le pseudo.
  function pick(title, choose) {
    fetch("api/people", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (d) {
      var find = el("input"), list = el("div", "ms-people");
      find.type = "search"; find.placeholder = S.search; find.setAttribute("aria-label", S.search);
      function show() {
        var q = find.value.trim().toLowerCase(); list.textContent = "";
        d.people.forEach(function (p) {
          if (p.pseudo.toLowerCase().indexOf(q) < 0) { return; }
          var row = btn("", function () { shut(); choose(p.id); }, "ms-room ms-person"), pic = el("span", "av", p.pseudo.charAt(0).toUpperCase());
          if (p.avatar) {
            var img = el("img"); img.alt = ""; img.onerror = function () { this.remove(); };
            img.src = root.dataset.profile + "avatar/" + p.id + "?v=" + p.avatar; pic.appendChild(img);
          }
          row.appendChild(pic); row.appendChild(el("span", "", p.pseudo)); list.appendChild(row);
        });
        if (!list.firstChild) { list.appendChild(el("p", "muted", S.no_people)); }
      }
      find.oninput = show; show();
      open(title, [find, list]); find.focus();
    }).catch(function () { err("generic"); });
  }
  function report(m) {
    var why = el("textarea"), status = el("p", "ms-bad"); why.rows = 3; why.maxLength = 1000; why.placeholder = S.report_why; why.setAttribute("aria-label", S.report_why);
    open(S.report_msg + " " + m.pseudo, [el("blockquote", "ms-quote", m.body), el("p", "", S.report_info), why, status], [btn(S.report_send, function () {
      var b = this; b.disabled = true;
      api("api/report", { id: m.id, why: why.value }).then(function () {
        var go = el("a", "", S.open_support); go.href = root.dataset.support;
        open(S.report_done, [el("p", "", S.report_follow), go]);
      }).catch(function (e) { b.disabled = false; status.textContent = S["e_" + e.message] || S.e_generic; });
    }, "btn")]);
  }
  function sure(text, label, fn) { open(text, [], [btn(label, function () { shut(); fn(); }, "btn")]); }
  function options(m) {
    var nodes = [];
    if (m.history.length) {
      nodes.push(btn(S.journal, function () {
        var lines = m.history.map(function (h) { return el("blockquote", "ms-quote", S.before + " " + h.body); });
        lines.push(el("blockquote", "ms-quote", S.now + " " + m.body));
        open(S.journal, lines);
      }, "btn ghost ms-opt"));
    }
    if (!m.deleted) { nodes.push(btn(S.del, function () { shut(); act("delete", { id: m.id }); }, "btn ghost ms-opt")); }
    if (ADMIN) { nodes.push(btn(S.erase, function () { sure(S.confirm_erase, S.erase, function () { act("erase", { id: m.id }); }); }, "btn ghost ms-opt")); }
    open(S.options, nodes);
  }
  // Réponse ou modification en cours : un bandeau au-dessus du champ.
  function context(reply, edit) {
    if (edit || st.editing) { $("text").value = edit ? edit.body : ""; }
    st.reply = reply ? reply.id : 0; st.editing = edit ? edit.id : 0;
    $("ctx").hidden = !(reply || edit);
    $("ctxt").textContent = edit ? S.editing : reply ? S.replying + " " + reply.pseudo : "";
    $("send").textContent = edit ? S.save : S.send;
    if (reply || edit) { $("text").focus(); }
  }
  function err(code) { $("err").textContent = code ? (S["e_" + code] || S.e_generic) : ""; }

  function api(path, body) {
    var init = { credentials: "same-origin", cache: "no-store", headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF } };
    if (body) { init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    return fetch(path, init).then(function (r) {
      return r.json().then(function (d) {
        if (r.status === 401) { location.reload(); }
        if (!r.ok) { throw new Error(d.error); }
        return d;
      });
    });
  }
  function act(name, body) {
    err("");
    return api("api/" + name, body).then(function (d) {
      if (d.room) { select(d.room); } else { poll(); }
      return true;
    }).catch(function (e) { err(e.message); return false; });
  }
  function group(what, target) { return act("group", { room: st.room, what: what, target: target }); }

  function select(id) {
    st.room = id; st.rev = 0; st.data = null; st.msgs = {}; st.panel = false; context(null, null);
    $("log").textContent = ""; $("head").textContent = ""; $("panel").hidden = true; $("form").hidden = true;
    $("note").textContent = ""; $("text").value = ""; err("");
    root.classList.add("open");
    history.replaceState(null, "", "#" + id);        // retrouver le salon au retour d'un profil
    poll();
  }

  function poll() {
    clearTimeout(st.timer);
    var seq = ++st.seq, room = st.room;
    api("api/state" + (room ? "?room=" + room + "&after=" + st.rev + (st.staff ? "&staff=1" : "") : "")).then(function (d) {
      if (seq !== st.seq) { return; }
      if (room && !d.room) { st.room = 0; root.classList.remove("open"); $("log").textContent = ""; $("head").textContent = ""; $("form").hidden = true; $("panel").hidden = true; $("note").textContent = ""; }
      drawRooms(d.rooms);
      if (d.room) { drawRoom(d.room, d.rooms); }
    }).catch(function () {}).then(function () {
      if (seq === st.seq) { st.timer = setTimeout(tick, 3000); }
    });
  }
  function tick() { if (document.hidden) { st.timer = setTimeout(tick, 3000); } else { poll(); } }

  function drawRooms(rooms) {
    var box = $("rooms"); box.textContent = "";
    ["public", "pgroup", "group", "dm"].forEach(function (kind) {
      var list = rooms.filter(function (r) { return r.kind === kind; });
      if (!list.length) { return; }
      box.appendChild(el("h2", "", S["k_" + kind]));
      list.forEach(function (r) {
        var b = btn(r.kind === "public" ? S.general : (r.name || "#" + r.id), function () { select(r.id); }, "ms-room" + (r.id === st.room ? " on" : ""));
        if (r.unread && r.id !== st.room) { b.appendChild(el("span", "ms-count", r.unread)); }
        box.appendChild(b);
      });
    });
  }

  function drawRoom(room, rooms) {
    var changed = !st.data || JSON.stringify([st.data.members, st.data.member, st.data.code]) !== JSON.stringify([room.members, room.member, room.code]);
    st.data = room; st.rev = room.rev;
    if (changed) {
      var entry = rooms.filter(function (r) { return r.id === room.id; })[0] || {};
      var head = $("head"); head.textContent = "";
      head.appendChild(btn("←", function () { st.room = 0; st.seq++; root.classList.remove("open"); history.replaceState(null, "", location.pathname); poll(); }, "btn ghost ms-back"));
      head.lastChild.setAttribute("aria-label", S.back);
      var title = el("strong", "", room.kind === "public" ? S.general : entry.name);
      if (entry.peer) {
        head.appendChild(avatar(entry.peer, entry.name, entry.avatar));
        var link = who(entry.peer, "ms-name"); link.textContent = entry.name; title.textContent = ""; title.appendChild(link);
      }
      head.appendChild(title);
      if (room.kind === "pgroup" && !room.member && !GUEST) { head.appendChild(btn(S.join, function () { group("join"); }, "btn")); }
      if (room.kind === "group" || room.kind === "pgroup") {
        head.appendChild(btn(S.members, function () { st.panel = !st.panel; $("panel").hidden = !st.panel; }));
      }
      if (MOD && (room.kind === "public" || room.kind === "pgroup")) {
        var sw = btn(S.staff_mode, function () {
          var keep = !st.staff; st.staff = keep; select(st.room); st.staff = keep;
        }, "btn ghost ms-staff");
        sw.setAttribute("aria-pressed", st.staff);
        head.appendChild(sw);
      }
      drawPanel(room);
      $("form").hidden = !room.write;
      var secret = room.kind === "group" || room.kind === "dm";
      $("note").textContent = (GUEST ? S.guest_note + " " : "") + (secret ? S.private_note + " " : "") + S.limit_note;
    }
    var log = $("log"), bottom = log.scrollHeight - log.scrollTop - log.clientHeight < 60 || !log.firstChild;
    room.messages.forEach(function (m) { drawMessage(m); });
    Object.keys(st.msgs).forEach(function (id) {             // les plus anciens sortent au-delà de la limite
      if (Number(id) < room.first) { st.msgs[id].remove(); delete st.msgs[id]; }
    });
    if (bottom) { log.scrollTop = log.scrollHeight; }
  }

  function drawPanel(room) {
    var box = $("panel"); box.textContent = ""; box.hidden = !st.panel;
    var boss = room.boss, staff = boss || room.member === "sub";
    room.members.forEach(function (p) {
      var row = el("div", "ms-member"); row.appendChild(avatar(p.id, p.pseudo, p.avatar));
      var name = who(p.id, "ms-name"); name.textContent = p.pseudo; row.appendChild(name);
      row.appendChild(el("span", "badge", S["r_" + p.role]));
      if (p.role !== "owner" && (boss || (staff && p.role === "member"))) {
        if (boss) { row.appendChild(btn(p.role === "sub" ? S.demote : S.promote, function () { group(p.role === "sub" ? "demote" : "promote", p.id); })); }
        row.appendChild(btn(S.kick, function () { if (confirm(S.confirm_kick)) { group("kick", p.id); } }));
      }
      box.appendChild(row);
    });
    if (staff) {
      box.appendChild(btn(S.invite, function () { pick(S.invite, function (id) { group("invite", id); }); }));
      box.appendChild(el("span", "badge", S.code + " " + room.code));
      box.appendChild(btn(S.new_code, function () { group("new_code"); }));
    }
    if (boss) { box.appendChild(btn(S.delete_group, function () { if (confirm(S.confirm_group)) { group("delete"); } })); }
    if (room.member && room.member !== "owner") { box.appendChild(btn(S.leave, function () { group("leave"); })); }
  }

  function drawMessage(m) {
    var old = st.msgs[m.id];
    if (m.hidden) { if (old) { old.remove(); delete st.msgs[m.id]; } return; }
    var row = el("div", "ms-row" + (m.mine ? " mine" : "") + (m.deleted ? " gone" : ""));
    var time = new Date(m.created * 1000).toLocaleString(LANG, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    var meta = el("div", "ms-who"), author = who(m.uid, "ms-name");
    author.textContent = m.pseudo;
    meta.appendChild(avatar(m.uid, m.pseudo, m.avatar)); meta.appendChild(author);
    meta.appendChild(el("small", "", time + (m.edited ? " · " + S.edited : "")));
    row.appendChild(meta);
    var node = el("div", "ms-msg");
    if (m.re) { node.appendChild(el("span", "ms-quote", m.re.gone ? S.deleted : m.re.pseudo + " : " + m.re.body)); }
    node.appendChild(el("div", "ms-body", m.body));
    row.appendChild(node);
    var acts = el("div", "ms-acts");
    function link(label, fn) { acts.appendChild(btn(label, fn, "ms-link")); }
    if (m.deleted) { acts.appendChild(el("small", "", m.deleted === 1 ? S.del_author : S.del_staff)); }
    var write = st.data.write;
    if (!m.deleted && write && !m.mine) { link(S.reply, function () { context(m, null); }); }
    if (!m.deleted && write && m.mine) { link(S.edit, function () { context(null, m); }); }
    if (!m.deleted && ((m.mine && write) || (st.data.moderate && !st.data.staff))) {
      // Sans mode staff, seuls le propriétaire et les sous-propriétaires d'un groupe suppriment depuis le message.
      if (m.mine || st.data.member === "owner" || st.data.member === "sub") {
        link(S.del, function () { sure(S.confirm_del, S.del, function () { act("delete", { id: m.id }); }); });
      }
    }
    if (!m.deleted && !m.mine && !GUEST && !MOD) { link(S.report, function () { report(m); }); }
    if (st.data.staff) { acts.appendChild(btn("⋯ " + S.options, function () { options(m); }, "btn ghost ms-small")); }
    row.appendChild(acts);
    if (old) { old.replaceWith(row); } else { $("log").appendChild(row); }
    st.msgs[m.id] = row;
  }

  var sending = false;
  $("form").onsubmit = function (ev) {
    ev.preventDefault();
    var text = $("text").value.trim(), edit = st.editing;
    if (!text || sending) { return; }
    sending = true;
    act(edit ? "edit" : "send", edit ? { id: edit, body: text } : { room: st.room, body: text, reply: st.reply }).then(function (ok) {
      sending = false;
      if (ok) { context(null, null); $("text").value = ""; }
    });
  };
  $("text").onkeydown = function (ev) {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); $("form").requestSubmit(); }
    if (ev.key === "Escape") { context(null, null); }
  };
  $("cancel").textContent = S.cancel; $("cancel").onclick = function () { context(null, null); };
  $("text").setAttribute("aria-label", S.placeholder); $("text").placeholder = S.placeholder; $("send").textContent = S.send;

  if (!GUEST) {
    var bar = $("new");
    bar.appendChild(btn(S.new_dm, function () { pick(S.new_dm, function (id) { act("direct", { id: id }); }); }, "ms-link"));
    bar.appendChild(btn(S.new_group, function () {
      var name = prompt(S.ask_name); if (name) { act("create", { name: name, public: confirm(S.ask_public) }); }
    }, "ms-link"));
    bar.appendChild(btn(S.join_code, function () { var c = prompt(S.ask_code); if (c) { act("join_code", { code: c }); } }, "ms-link"));
  }
  var saved = parseInt(location.hash.slice(1), 10);
  if (saved > 0) { select(saved); } else { poll(); }
})();
