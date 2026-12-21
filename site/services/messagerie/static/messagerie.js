(function () {
  "use strict";
  var root = document.getElementById("ms");
  if (!root) { return; }
  var S = JSON.parse(root.dataset.strings), CSRF = root.dataset.csrf, GUEST = root.dataset.guest === "1";
  var LANG = document.documentElement.lang || "en";
  function $(id) { return document.getElementById("ms-" + id); }
  var st = { room: 0, rev: 0, data: null, msgs: {}, panel: false, editing: 0, seq: 0, timer: 0 };

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function btn(text, fn, cls) { var b = el("button", cls || "btn ghost", text); b.type = "button"; b.onclick = fn; return b; }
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
    st.room = id; st.rev = 0; st.data = null; st.msgs = {}; st.panel = false; st.editing = 0;
    $("log").textContent = ""; $("head").textContent = ""; $("panel").hidden = true; $("form").hidden = true;
    $("note").textContent = ""; $("text").value = ""; $("send").textContent = S.send; err("");
    root.classList.add("open");
    poll();
  }

  function poll() {
    clearTimeout(st.timer);
    var seq = ++st.seq, room = st.room;
    api("api/state" + (room ? "?room=" + room + "&after=" + st.rev : "")).then(function (d) {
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
    ["public", "pgroup", "group", "dm", "watch"].forEach(function (kind) {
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
      head.appendChild(btn("←", function () { st.room = 0; st.seq++; root.classList.remove("open"); poll(); }, "btn ghost ms-back"));
      head.lastChild.setAttribute("aria-label", S.back);
      head.appendChild(el("strong", "", room.kind === "public" ? S.general : entry.name));
      if (room.kind === "pgroup" && !room.member && !GUEST) { head.appendChild(btn(S.join, function () { group("join"); }, "btn")); }
      if (room.kind === "group" || room.kind === "pgroup") {
        head.appendChild(btn(S.members, function () { st.panel = !st.panel; $("panel").hidden = !st.panel; }));
      }
      var report = el("a", "btn ghost", S.report); report.href = root.dataset.support;
      if (!GUEST) { head.appendChild(report); }
      drawPanel(room);
      $("form").hidden = !room.write; $("send").textContent = st.editing ? S.save : S.send;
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
      var row = el("div", "ms-member"); row.appendChild(el("span", "", p.pseudo));
      row.appendChild(el("span", "badge", S["r_" + p.role]));
      if (p.role !== "owner" && (boss || (staff && p.role === "member"))) {
        if (boss) { row.appendChild(btn(p.role === "sub" ? S.demote : S.promote, function () { group(p.role === "sub" ? "demote" : "promote", p.id); })); }
        row.appendChild(btn(S.kick, function () { if (confirm(S.confirm_kick)) { group("kick", p.id); } }));
      }
      box.appendChild(row);
    });
    if (staff) {
      box.appendChild(btn(S.invite, function () { var p = prompt(S.ask_pseudo); if (p) { group("invite", p); } }));
      box.appendChild(el("span", "badge", S.code + " " + room.code));
      box.appendChild(btn(S.new_code, function () { group("new_code"); }));
    }
    if (boss) { box.appendChild(btn(S.delete_group, function () { if (confirm(S.confirm_group)) { group("delete"); } })); }
    if (room.member && room.member !== "owner") { box.appendChild(btn(S.leave, function () { group("leave"); })); }
  }

  function drawMessage(m) {
    var node = el("div", "ms-msg" + (m.mine ? " mine" : ""));
    var time = new Date(m.created * 1000).toLocaleString(LANG, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    node.appendChild(el("small", "", m.pseudo + " · " + time + (m.edited && !m.deleted ? " · " + S.edited : "")));
    node.appendChild(el("div", m.deleted ? "muted" : "ms-body", m.deleted ? S.deleted : m.body));
    if (!m.deleted && st.data.write && m.mine) {
      node.appendChild(btn(S.edit, function () { st.editing = m.id; $("text").value = m.body; $("send").textContent = S.save; $("text").focus(); }, "ms-link"));
    }
    if (!m.deleted && ((m.mine && st.data.write) || st.data.moderate)) {
      node.appendChild(btn(S.del, function () { if (confirm(S.confirm_del)) { act("delete", { id: m.id }); } }, "ms-link"));
    }
    if (st.msgs[m.id]) { st.msgs[m.id].replaceWith(node); } else { $("log").appendChild(node); }
    st.msgs[m.id] = node;
  }

  var sending = false;
  $("form").onsubmit = function (ev) {
    ev.preventDefault();
    var text = $("text").value.trim(), edit = st.editing;
    if (!text || sending) { return; }
    sending = true;
    act(edit ? "edit" : "send", edit ? { id: edit, body: text } : { room: st.room, body: text }).then(function (ok) {
      sending = false;
      if (ok) { $("text").value = ""; st.editing = 0; $("send").textContent = S.send; }
    });
  };
  $("text").onkeydown = function (ev) {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); $("form").requestSubmit(); }
    if (ev.key === "Escape" && st.editing) { st.editing = 0; this.value = ""; $("send").textContent = S.send; }
  };
  $("text").setAttribute("aria-label", S.placeholder); $("text").placeholder = S.placeholder; $("send").textContent = S.send;

  if (!GUEST) {
    var bar = $("new");
    bar.appendChild(btn(S.new_dm, function () { var p = prompt(S.ask_pseudo); if (p) { act("direct", { pseudo: p }); } }));
    bar.appendChild(btn(S.new_group, function () {
      var name = prompt(S.ask_name); if (name) { act("create", { name: name, public: confirm(S.ask_public) }); }
    }));
    bar.appendChild(btn(S.join_code, function () { var c = prompt(S.ask_code); if (c) { act("join_code", { code: c }); } }));
  }
  poll();
})();
