/* Pages du hub (HTML/CSS/JS classique) : hub (cartes), liste des salons, salle d'attente, fiche d'un jeu, réglages admin.
   Les noms de joueurs et de salons sont toujours insérés avec textContent (jamais innerHTML). */
(function () {
  "use strict";
  var page = document.getElementById("gh-page");
  if (!page) { return; }
  var cfg = JSON.parse(document.getElementById("gh-cfg").textContent), T = cfg.t;

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text !== undefined) { e.textContent = text; }
    return e;
  }
  function button(cls, text, fn) {
    var b = el("button", cls, text);
    b.type = "button";
    b.addEventListener("click", fn);
    return b;
  }
  function api(method, path, body) {
    var opts = { method: method, credentials: "same-origin", headers: { "X-CSRF-Token": cfg.csrf, "X-Requested-With": "fetch" } };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    return fetch(cfg.base + path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        return r.ok ? j : Promise.reject(j && j.error ? j : { error: "http_" + r.status });
      });
    }, function () { return Promise.reject({ error: "generic" }); });
  }
  function fail(e) { alert((cfg.err && cfg.err[e && e.error]) || cfg.err.generic); }

  // Le jeu s'ouvre dans un nouvel onglet (sans dimensions : jamais une fenêtre) ; si le navigateur ou la coque le bloque,
  // il s'ouvre dans cet onglet. Le nom de l'onglet est propre au jeu et au mode : relancer le même jeu réutilise son onglet.
  function openGame(url, mode) {
    var w = window.open(url, "game-" + cfg.game + "-" + mode);
    if (!w) { location.href = url; }
  }

  // ── Hub : cartes qui se retournent ─────────────────────────────────
  function hub() {
    var cards = Array.prototype.slice.call(document.querySelectorAll(".gh-g"));
    function flip(card, on) {
      card.classList.toggle("is-flipped", on);
      var first = card.querySelector(on ? ".gh-back .gh-mode:not(.gh-mode-lock)" : ".gh-front .gh-cta");
      if (first) { first.focus({ preventScroll: true }); }
    }
    cards.forEach(function (card) {
      Array.prototype.forEach.call(card.querySelectorAll("[data-act]"), function (b) {
        b.addEventListener("click", function () {
          if (b.dataset.act === "open") { cards.forEach(function (c) { if (c !== card) { c.classList.remove("is-flipped"); } }); }
          flip(card, b.dataset.act === "open");
        });
      });
      card.addEventListener("keydown", function (e) { if (e.key === "Escape" && card.classList.contains("is-flipped")) { flip(card, false); } });
      // Un mode hors ligne s'ouvre dans un nouvel onglet ; « en ligne » mène aux salons, dans cet onglet.
      Array.prototype.forEach.call(card.querySelectorAll("a.gh-mode"), function (a) {
        var mode = a.dataset.tab.split("-").pop();
        if (mode === "online") { return; }
        a.addEventListener("click", function (e) {
          if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) { return; }
          e.preventDefault();
          openGame(a.href, mode);
        });
      });
    });
  }

  // ── Fiche d'un jeu solo ────────────────────────────────────────────
  function solo() {
    $("g-play").addEventListener("click", function () { openGame(cfg.base + "/play/" + cfg.game + "?mode=solo", "solo"); });
    scoreButtons();
  }
  // Classement : relu à l'arrivée, au retour sur l'onglet / la page (bouton « précédent » compris) et toutes les 10 s tant que la page est visible.
  function scoreButtons() {
    var box = $("g-board");
    if (!box || !cfg.scores) { return; }
    var busy = false;
    function render(rows) {
      box.textContent = "";
      if (!rows.length) { box.appendChild(el("p", "muted", T.no_scores)); return; }
      rows.forEach(function (r, i) {
        var row = el("div", "gh-row"), left = el("span", "", (i + 1) + ". " + r.pseudo), right = el("span", "");
        if (r.guest) { left.appendChild(document.createTextNode(" ")); left.appendChild(el("span", "badge", cfg.roles.guest)); }
        right.appendChild(el("strong", "", String(r.score)));
        if (cfg.scores_mod) {
          var d = button("btn ghost g-del", "", function () {
            if (!confirm(T.confirm_del)) { return; }
            api("POST", "/api/scores/" + cfg.game + "/delete", { uid: r.uid }).then(refresh, fail);
          });
          d.appendChild(Zevyk.icon("close")); d.setAttribute("aria-label", T.del_score);
          right.appendChild(document.createTextNode(" "));
          right.appendChild(d);
        }
        row.appendChild(left); row.appendChild(right); box.appendChild(row);
      });
    }
    function refresh() {
      if (busy) { return; }
      busy = true;
      api("GET", "/api/scores/" + cfg.game).then(function (d) { busy = false; render(d.rows || []); }, function () { busy = false; });
    }
    window.addEventListener("pageshow", refresh);                       // retour par « précédent » (cache du navigateur)
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { refresh(); } });
    setInterval(function () { if (!document.hidden) { refresh(); } }, 10000);
    refresh();
  }

  // ── Liste des salons d'un jeu multijoueur ──────────────────────────
  function lobby() {
    var listEl = $("g-rooms");
    function join(code) {
      api("POST", "/api/rooms/" + code + "/join", {}).then(function () { location.href = cfg.base + "/room/" + code; }, fail);
    }
    function render(data) {
      var resume = $("g-resume");
      resume.textContent = "";
      resume.hidden = !data.mine;
      if (data.mine) {
        var a = el("a", "", T.resume + " · " + data.mine);
        a.href = cfg.base + "/room/" + data.mine;
        resume.appendChild(a);
      }
      listEl.textContent = "";
      if (!data.rooms.length) { listEl.appendChild(el("p", "muted", T.rooms_none)); return; }
      data.rooms.forEach(function (r) {
        var row = el("div", "gh-rooms"), host = el("span", "", r.host_pseudo + " "), act = el("span", "gh-row");
        host.appendChild(el("span", "badge", cfg.roles[r.host_role] || r.host_role));
        if (r.private) { host.appendChild(document.createTextNode(" ")); host.appendChild(Zevyk.prepend(el("span", "badge", T.private), Zevyk.icon("lock"))); }
        row.appendChild(el("span", "", r.name));
        row.appendChild(host);
        row.appendChild(el("span", "", r.players.length + " / " + r.max));
        row.appendChild(el("span", "", T[r.state]));
        if (r.state === "waiting" && data.mine !== r.code) {
          if (r.players.length < r.max) { act.appendChild(button("btn", T.join, function () { join(r.code); })); }
          else { act.appendChild(el("span", "muted", T.full)); }
        }
        if (cfg.mod) {
          var v = el("a", "", T.view);
          v.href = cfg.base + "/room/" + r.code;
          act.appendChild(v);
        }
        row.appendChild(act);
        listEl.appendChild(row);
      });
    }
    function refresh() { api("GET", "/api/rooms?game=" + encodeURIComponent(cfg.game)).then(render, function () {}); }
    var create = $("g-create");
    if (create) {
      create.addEventListener("click", function () {
        api("POST", "/api/rooms", { game: cfg.game, name: $("g-name").value, private: $("g-private").checked }).then(function (r) { location.href = r.url; }, fail);
      });
    }
    $("g-join").addEventListener("click", function () {
      var code = $("g-code").value.trim().toUpperCase();
      if (code) { join(code); }
    });
    scoreButtons();
    refresh();
    setInterval(refresh, 3000);
  }

  // ── Salle d'attente ────────────────────────────────────────────────
  function room() {
    var code = cfg.code, me = cfg.me.id, last = null, timer = null;
    function playUrl() { return cfg.base + "/play/" + cfg.game + "/" + code; }
    function act(name, body) { return api("POST", "/api/rooms/" + code + "/" + name, body || {}); }
    function closed() {
      clearInterval(timer);
      $("r-players").textContent = "";
      $("r-players").appendChild(el("p", "muted", T.room_closed));
      ["r-ready", "r-start", "r-open", "r-leave"].forEach(function (id) { $(id).hidden = true; });
      $("r-mod").hidden = true;
    }
    function render(r) {
      last = r;
      var mine = null, host = r.host === me;
      r.players.forEach(function (p) { if (p.id === me) { mine = p; } });
      $("r-name").textContent = r.name;
      $("r-state").textContent = T[r.state];
      var list = $("r-players");
      list.textContent = "";
      r.players.forEach(function (p) {
        var row = el("div", "gh-row"), left = el("span", "", p.pseudo + " "), right = el("span", "gh-row");
        left.appendChild(el("span", "badge", cfg.roles[p.role] || p.role));
        if (p.host) { left.appendChild(document.createTextNode(" ")); left.appendChild(el("span", "badge", T.host)); }
        right.appendChild(el("span", "muted", p.ready ? T.ready : T.not_ready));
        if ((host || cfg.mod) && p.id !== me) {
          right.appendChild(button("btn ghost", T.kick, function () { act("kick", { uid: p.id }).then(poll, fail); }));
        }
        row.appendChild(left);
        row.appendChild(right);
        list.appendChild(row);
      });
      var waiting = r.state === "waiting", startable = r.players.length >= r.min && r.players.every(function (p) { return p.ready; });
      $("r-ready").hidden = !(mine && !host && waiting);
      $("r-ready").textContent = mine && mine.ready ? T.cancel_ready : T.im_ready;
      $("r-start").hidden = !(host && waiting);
      $("r-start").textContent = T.start;
      $("r-start").disabled = !startable;
      $("r-hint").textContent = host && waiting && !startable ? T.need_players.replace("{min}", r.min) : "";
      $("r-open").hidden = !(mine && r.state === "playing");
      $("r-open").textContent = T.open_game;
      $("r-leave").hidden = !mine;
      $("r-leave").textContent = T.leave;
      $("r-mod").hidden = !(cfg.mod || host);
      $("r-close").textContent = T.close_room;
      $("r-privwrap").hidden = !(cfg.mod || host);
      if (document.activeElement !== $("r-private")) { $("r-private").checked = !!r.private; }
    }
    function poll() { api("GET", "/api/rooms/" + code).then(render, function (e) { if (e && (e.error === "not_found" || e.error === "forbidden")) { closed(); } }); }
    $("r-ready").addEventListener("click", function () { act("ready", { ready: !(last && last.players.some(function (p) { return p.id === me && p.ready; })) }).then(poll, fail); });
    $("r-start").addEventListener("click", function () {
      // L'onglet est ouvert tout de suite (clic de l'utilisateur : jamais bloqué), puis dirigé vers le jeu.
      var w = window.open("", "game-" + cfg.game + "-online");
      act("start").then(function () { if (w) { w.location.href = playUrl(); } else { location.href = playUrl(); } poll(); },
                        function (e) { if (w) { w.close(); } fail(e); });
    });
    $("r-open").addEventListener("click", function () { openGame(playUrl(), "online"); });
    $("r-private").addEventListener("change", function (e) { act("visibility", { private: e.target.checked }).then(poll, fail); });
    $("r-leave").addEventListener("click", function () { act("leave").then(function () { location.href = cfg.lobby; }, fail); });
    $("r-close").addEventListener("click", function () {
      if (confirm(T.confirm_close)) { act("close").then(function () { location.href = cfg.lobby; }, fail); }
    });
    poll();
    timer = setInterval(poll, 2000);
  }

  // ── Réglages admin ─────────────────────────────────────────────────
  function admin() {
    var saved = $("a-saved");
    function save(row, patch) {
      api("POST", "/api/admin/games/" + row.dataset.gid, patch).then(function () {
        saved.hidden = false;
        setTimeout(function () { saved.hidden = true; }, 1500);
      }, fail);
    }
    Array.prototype.forEach.call(document.querySelectorAll("[data-gid]"), function (row) {
      Array.prototype.forEach.call(row.querySelectorAll(".a-access"), function (sel) {
        sel.addEventListener("change", function (e) { var a = {}; a[sel.dataset.mode] = e.target.value; save(row, { access: a }); });
      });
      row.querySelector(".a-pub").addEventListener("change", function (e) { save(row, { published: e.target.checked }); });
    });
    $("a-rescan").addEventListener("click", function () { api("POST", "/api/admin/rescan", {}).then(function () { location.reload(); }, fail); });
  }

  ({ hub: hub, solo: solo, lobby: lobby, room: room, admin: admin })[page.dataset.page]();
})();
