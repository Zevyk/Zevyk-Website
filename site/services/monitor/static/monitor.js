(function () {
  "use strict";
  var root = document.getElementById("mon");
  if (!root) { return; }
  var S = JSON.parse(root.dataset.strings);
  var F = JSON.parse(root.dataset.flags);
  var CSRF = root.dataset.csrf;
  var SELF = root.dataset.self;

  function $(sel, parent) { return (parent || document).querySelector(sel); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text != null) { e.textContent = text; }
    return e;
  }
  function fmt(tpl, vars) { return tpl.replace(/\{(\w+)\}/g, function (m, k) { return vars[k] != null ? vars[k] : m; }); }
  function errText(e) { return (S.err && S.err[e.message]) || S.err.generic; }
  function show(node, on) { node.hidden = !on; }
  function flash(node, text, bad) {
    node.hidden = !text;
    node.textContent = text || "";
    node.classList.toggle("err", !!bad);
  }
  function hms(ts) { return new Date(ts * 1000).toLocaleTimeString([], { hour12: false }); }
  function day(ts) { return ts ? new Date(ts * 1000).toLocaleDateString() : "—"; }
  function bytes(n) {
    if (n == null) { return "—"; }
    var u = ["o", "Ko", "Mo", "Go"], i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i ? n.toFixed(1) : n) + " " + u[i];
  }
  function debounce(fn, ms) { var t; return function () { clearTimeout(t); t = setTimeout(fn, ms); }; }

  // ── Appels à l'API du service ────────────────────────────────────────
  function api(path, opts) {
    opts = opts || {};
    var init = { credentials: "same-origin", cache: "no-store", method: opts.method || "GET",
                 headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF } };
    if (opts.json !== undefined) {
      init.body = JSON.stringify(opts.json);
      init.headers["Content-Type"] = "application/json";
      if (!opts.method) { init.method = "POST"; }
    }
    if (opts.form) { init.body = opts.form; init.method = "POST"; }
    return fetch(path, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (data) {
        if (r.status === 401) { location.reload(); throw new Error("session"); }
        if (r.status === 503 && data && data.error === "unavailable") { location.reload(); throw new Error("unavailable"); }
        if (!r.ok) { var err = new Error((data && data.error) || "generic"); err.status = r.status; throw err; }
        return data;
      });
    });
  }

  // ── Onglets ──────────────────────────────────────────────────────────
  var tabs = [].slice.call(document.querySelectorAll("[data-tab]"));
  var panels = {};
  [].forEach.call(document.querySelectorAll("[data-panel]"), function (p) { panels[p.dataset.panel] = p; });
  var hooks = {}, current = null;

  function openTab(name) {
    if (!panels[name]) { name = "overview"; }
    if (current && hooks[current] && hooks[current].hide) { hooks[current].hide(); }
    current = name;
    tabs.forEach(function (b) {
      var on = b.dataset.tab === name;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    Object.keys(panels).forEach(function (k) { panels[k].hidden = k !== name; });
    if (hooks[name] && hooks[name].show) { hooks[name].show(); }
    try { history.replaceState(null, "", "#" + name); } catch (e) { /* iframe */ }
  }
  tabs.forEach(function (b) { b.addEventListener("click", function () { openTab(b.dataset.tab); }); });

  // ── Vue d'ensemble : statistiques en direct ──────────────────────────
  var live = $("#live");
  var pingMs = null;

  function setStat(id, value, pct, level, sub) {
    var c = $("#st-" + id);
    $(".v", c).textContent = value;
    $(".bar > i", c).style.width = Math.max(0, Math.min(100, pct || 0)) + "%";
    c.dataset.level = level || "";
    $(".sub", c).textContent = sub || "";
  }
  function level(v, warn, danger) { return v >= danger ? "danger" : (v >= warn ? "warn" : ""); }
  function gb(n) { return (n / 1073741824).toFixed(1).replace(".", ","); }
  function uptime(s) {
    var d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    return (d ? d + " j " : "") + h + " h " + m + " min";
  }

  // Quelles actions proposer selon l'état (pas de « Démarrer » sur ce qui tourne, pas d'« Arrêter » sur ce qui est arrêté)
  function actionsFor(u) {
    if (!u.managed) { return []; }
    if (u.state === "running") { return u.stoppable === false ? ["restart"] : ["restart", "stop"]; }
    if (u.state === "stopped") { return ["start"]; }
    return ["restart"];                                          // planté
  }
  var BTN = { start: "btn small", restart: "btn ghost small", stop: "btn danger small" };

  function renderUnits(units, tbody, withActions) {
    var rows = tbody._rows = tbody._rows || {};
    var seen = {};
    units.forEach(function (u) {
      seen[u.id] = true;
      var r = rows[u.id];
      if (!r) {
        r = rows[u.id] = { tr: el("tr"), name: el("td"), port: withActions ? el("td", "mono") : null, state: el("td"),
                           pill: el("span", "pill"), btn: {}, cur: null, busyUntil: 0 };
        r.state.appendChild(r.pill);
        r.tr.appendChild(r.name);
        if (r.port) { r.tr.appendChild(r.port); }
        r.tr.appendChild(r.state);
        if (withActions) {
          var cell = el("td"), box = el("div", "actions");
          ["start", "restart", "stop"].forEach(function (a) {
            var b = el("button", BTN[a], S[a]);
            b.type = "button"; b.hidden = true;
            b.addEventListener("click", function () { unitAction(u.id, r.name.textContent, a); });
            r.btn[a] = b; box.appendChild(b);
          });
          cell.appendChild(box); r.tr.appendChild(cell);
        }
        tbody.appendChild(r.tr);
      }
      r.name.textContent = u.name;
      if (r.port) { r.port.textContent = u.port || "\u2014"; }
      r.pill.textContent = S.status[u.state] || u.state;
      r.pill.className = "pill " + u.state;
      if (withActions) {
        var now = Date.now();
        if (r.busyUntil && (now >= r.busyUntil || u.state !== r.cur)) { r.busyUntil = 0; }   // l'état a changé : c'est fini
        if (!r.busyUntil) { r.cur = u.state; }
        var wanted = actionsFor(u);
        ["start", "restart", "stop"].forEach(function (a) {
          r.btn[a].hidden = wanted.indexOf(a) < 0;
          r.btn[a].disabled = r.busyUntil > 0;                                              // pas de double clic
        });
      }
    });
    Object.keys(rows).forEach(function (id) {
      if (!seen[id]) { tbody.removeChild(rows[id].tr); delete rows[id]; }
    });
  }

  function renderStats(d) {
    show($("#no-psutil"), !d.psutil);
    if (d.psutil) {
      setStat("cpu", d.cpu + " %", d.cpu, level(d.cpu, 70, 90), fmt(S.cores, { n: d.cores }) + (d.load ? " · " + S.load + " " + d.load.join(" ") : ""));
      setStat("ram", gb(d.ram.used) + " / " + gb(d.ram.total) + " " + S.gb, d.ram.percent, level(d.ram.percent, 75, 90), d.ram.percent + " %");
      setStat("temp", d.temp == null ? "—" : d.temp + " °C", d.temp || 0, d.temp == null ? "" : level(d.temp, 70, 85), S.uptime + " " + uptime(d.uptime));
    }
    if (pingMs != null) { setStat("ping", Math.round(pingMs) + " ms", pingMs / 3, level(pingMs, 150, 400), S.ping_sub); }
    renderUnits(d.units, $("#ov-units"), false);
    if (panels.services && d.psutil) {
      $("#sv-cpu").textContent = d.cpu + " %";
      $("#sv-ram").textContent = gb(d.ram.used) + " / " + gb(d.ram.total) + " " + S.gb;
      $("#sv-temp").textContent = d.temp == null ? "—" : d.temp + " °C";
      $("#sv-disk").textContent = d.disk == null ? "—" : d.disk + " %";
    }
    if (panels.services) { renderUnits(d.units, $("#svc-units"), true); }
  }

  function pollStats() {
    if (document.hidden) { setTimeout(pollStats, 1500); return; }
    var t0 = performance.now();
    api("api/stats").then(function (d) {
      pingMs = performance.now() - t0;
      live.className = "live on";
      renderStats(d);
    }).catch(function (e) {
      if (e.message !== "session" && e.message !== "unavailable") { live.className = "live off"; }
    }).then(function () { setTimeout(pollStats, 1000); });
  }

  $("#ping-run").addEventListener("click", function () {
    var btn = this, out = $("#ping-result"), times = [], lost = 0, n = 10;
    btn.disabled = true;
    out.textContent = S.ping_running;
    (function next(i) {
      if (i === n) {
        var sum = times.reduce(function (a, b) { return a + b; }, 0);
        out.textContent = times.length ? fmt(S.ping_result, { min: Math.round(Math.min.apply(null, times)), avg: Math.round(sum / times.length),
          max: Math.round(Math.max.apply(null, times)), loss: Math.round(lost * 100 / n) }) : S.ping_fail;
        btn.disabled = false;
        return;
      }
      var t0 = performance.now();
      fetch("api/ping", { credentials: "same-origin", cache: "no-store", headers: { "X-Requested-With": "fetch" } })
        .then(function (r) { if (!r.ok) { throw new Error("bad"); } return r.json(); })
        .then(function () { times.push(performance.now() - t0); })
        .catch(function () { lost++; })
        .then(function () { setTimeout(function () { next(i + 1); }, 120); });
    })(0);
  });

  // ── Logs (serveur et commandes) ──────────────────────────────────────
  function LogView(cfg) {
    var box = cfg.box, last = 0, timer = null, active = false, gen = 0, lines = 0, epoch = 0;
    function atBottom() { return box.scrollHeight - box.scrollTop - box.clientHeight < 40; }
    function add(entries) {
      var stick = atBottom();
      entries.forEach(function (e) { box.appendChild(cfg.render(e)); lines++; });
      while (lines > 3000) { box.removeChild(box.firstChild); lines--; }
      if (stick) { box.scrollTop = box.scrollHeight; }
    }
    function tick(g) {
      if (!active || g !== gen) { return; }
      if (document.hidden) { timer = setTimeout(function () { tick(g); }, 1500); return; }
      var p = cfg.params(); p.after = last; p.limit = 500;
      api(cfg.url + "?" + new URLSearchParams(p).toString()).then(function (d) {
        if (g !== gen) { return; }
        if (d.epoch && epoch && d.epoch !== epoch) { epoch = d.epoch; api_reset(); return; }   // le lecteur de journal a redémarré
        epoch = d.epoch || epoch;
        if (d.entries.length) { add(d.entries); }
        last = d.last;
        flash($("#log-err"), d.error === "unreachable" ? S.logs_unreachable : (d.error || ""), true);
        if (cfg.onData) { cfg.onData(d); }
      }).catch(function () { /* on réessaie au prochain tick */ }).then(function () {
        if (active && g === gen) { timer = setTimeout(function () { tick(g); }, 1000); }
      });
    }
    var api_reset = function () { gen++; clearTimeout(timer); box.textContent = ""; lines = 0; last = 0; if (active) { tick(gen); } };
    return {
      start: function () { active = true; this.reset(); },
      stop: function () { active = false; clearTimeout(timer); },
      reset: api_reset
    };
  }

  function row(cls, parts) {
    var d = el("div", "ll " + cls);
    parts.forEach(function (p) { d.appendChild(el("span", p[0], p[1])); });
    return d;
  }

  if (panels.logs) {
    var q = $("#log-q"), srcSel = $("#log-source");
    var server = LogView({
      box: $("#logbox-server"), url: "api/logs",
      params: function () { return { q: q.value.trim(), source: srcSel.value }; },
      render: function (e) { return row("lv-" + e.level.toLowerCase(), [["t", hms(e.ts)], ["lv", e.level], ["src", e.source], ["msg", e.message]]); },
      onData: function (d) {
        var have = [].map.call(srcSel.options, function (o) { return o.value; });
        d.sources.forEach(function (s) { if (have.indexOf(s) < 0) { var o = el("option", "", s); o.value = s; srcSel.appendChild(o); } });
      }
    });
    var cmd = F.cmdlogs ? LogView({
      box: $("#logbox-cmd"), url: "api/cmdlogs",
      params: function () { return { q: q.value.trim() }; },
      render: function (e) {
        var msg = e.event ? (S["ev_" + e.event] || e.event) + (e.detail ? " (" + e.detail + ")" : "") : "$ " + e.cmd;
        return row("lv-info", [["t", hms(e.ts)], ["lv", e.web], ["src", e.unix], ["msg", msg]]);
      }
    }) : null;
    var which = "server";
    function pickSource(name) {
      which = name;
      [].forEach.call(document.querySelectorAll("[data-logsrc]"), function (b) { b.classList.toggle("on", b.dataset.logsrc === name); });
      show($("#logbox-server"), name === "server");
      if ($("#logbox-cmd")) { show($("#logbox-cmd"), name === "cmd"); }
      show(srcSel, name === "server");
      server.stop(); if (cmd) { cmd.stop(); }
      (name === "server" ? server : cmd).start();
    }
    [].forEach.call(document.querySelectorAll("[data-logsrc]"), function (b) { b.addEventListener("click", function () { pickSource(b.dataset.logsrc); }); });
    var again = debounce(function () { (which === "server" ? server : cmd).reset(); }, 300);
    q.addEventListener("input", again);
    srcSel.addEventListener("change", function () { server.reset(); });
    hooks.logs = { show: function () { pickSource(which); }, hide: function () { server.stop(); if (cmd) { cmd.stop(); } } };
  }

  // ── Terminal (xterm.js <-> pont WebSocket system/term_bridge.py) ─────
  if (panels.terminal) {
    var tbox = $("#term-box"), tState = $("#term-state"), tWho = $("#term-who"), tMsg = $("#term-msg");
    var term = null, fit = null, ws = null, tgen = 0, tdone = false, enc = new TextEncoder();
    var tState_ = function (kind, text) { tState.className = "pill " + kind; tState.textContent = text; };
    var refit = function () { if (fit && !panels.terminal.hidden) { try { fit.fit(); } catch (e) { /* pas encore affiché */ } } };
    var tsend = function (data) { if (ws && ws.readyState === 1) { ws.send(data); } };
    var tctrl = function (obj) { tsend(JSON.stringify(obj)); };

    // ── Confort sur téléphone : barre de touches, plein écran, taille du texte ──
    var tcard = $("#term-card"), ctrlOn = false, coarse = window.matchMedia("(pointer: coarse)"), small = window.matchMedia("(max-width: 800px)");
    var fontSize = function () {
      var n = 0;
      try { n = parseInt(localStorage.getItem("term-font"), 10); } catch (e) { /* stockage indisponible */ }
      return n >= 1 && n <= 40 ? n : (small.matches ? 13 : 14);
    };
    var setFont = function (delta) {
      if (!term) { return; }
      var n = Math.max(1, Math.min(40, term.options.fontSize + delta));
      term.options.fontSize = n;
      try { localStorage.setItem("term-font", String(n)); } catch (e) { /* tant pis */ }
      refit(); focusTerm();
    };
    // Sur écran tactile on ne donne jamais le focus de force : ça ouvrirait le clavier à chaque bouton.
    var focusTerm = function () { if (term && !coarse.matches) { term.focus(); } };
    var setCtrl = function (on) { ctrlOn = on; var b = $("#term-ctrl"); b.setAttribute("aria-pressed", on ? "true" : "false"); };
    var setFull = function (on) {
      tcard.classList.toggle("full", on);
      document.body.classList.toggle("termfull", on);
      setTimeout(function () { refit(); focusTerm(); }, 50);
    };
    var cursorKey = function (letter) { return (term && term.modes.applicationCursorKeysMode ? "\x1bO" : "\x1b[") + letter; };
    var KEYS = { esc: "\x1b", tab: "\t" };
    var pressKey = function (k) {
      if (k === "ctrl") { setCtrl(!ctrlOn); return; }
      var out = { up: "A", down: "B", right: "C", left: "D" }[k];
      out = out ? cursorKey(out) : KEYS[k] || k;
      if (ctrlOn && out.length === 1) { setCtrl(false); out = String.fromCharCode(out.toUpperCase().charCodeAt(0) & 31); }
      tsend(enc.encode(out));
    };
    [].forEach.call(document.querySelectorAll("#term-keys button"), function (b) {
      var done = false;
      b.setAttribute("tabindex", "-1");
      b.addEventListener("pointerdown", function (e) { e.preventDefault(); done = true; pressKey(b.dataset.k); });   // sans voler le focus : le clavier reste ouvert
      b.addEventListener("click", function () { if (!done) { pressKey(b.dataset.k); } done = false; });             // clavier physique, lecteur d'écran
    });
    $("#term-smaller").addEventListener("click", function () { setFont(-1); });
    $("#term-bigger").addEventListener("click", function () { setFont(1); });
    $("#term-full").addEventListener("click", function () { setFull(!tcard.classList.contains("full")); });

    var ensureTerm = function () {
      if (term) { return true; }
      if (typeof Terminal === "undefined") { flash(tMsg, S.term_assets, true); tState_("crashed", S.term_disconnected); return false; }
      term = new Terminal({ cursorBlink: true, fontSize: fontSize(), scrollback: 5000,
        fontFamily: "ui-monospace, 'JetBrains Mono', Consolas, monospace",
        theme: { background: "#05070d", foreground: "#e5e7eb", cursor: "#22d3ee", selectionBackground: "#1e3a8a" } });
      if (typeof FitAddon !== "undefined") { fit = new FitAddon.FitAddon(); term.loadAddon(fit); }
      term.open(tbox);
      var ta = tbox.querySelector("textarea");                    // clavier du téléphone : ni correction, ni majuscule auto
      if (ta) { ta.setAttribute("autocapitalize", "none"); ta.setAttribute("autocorrect", "off"); ta.setAttribute("autocomplete", "off"); ta.setAttribute("spellcheck", "false"); ta.setAttribute("enterkeyhint", "enter"); }
      term.onData(function (d) {
        if (ctrlOn && d.length === 1) {                          // bouton Ctrl enfoncé : la touche suivante devient Ctrl+touche
          var code = d.toUpperCase().charCodeAt(0);
          if (code >= 64 && code <= 95) { d = String.fromCharCode(code & 31); }
          setCtrl(false);
        }
        tsend(enc.encode(d));
      });
      term.onBinary(function (d) {
        var b = new Uint8Array(d.length);
        for (var i = 0; i < d.length; i++) { b[i] = d.charCodeAt(i) & 255; }
        tsend(b);
      });
      term.onResize(function (s) { tctrl({ resize: [s.cols, s.rows] }); });
      window.addEventListener("resize", refit);
      if (window.ResizeObserver) { new ResizeObserver(refit).observe(tbox); }
      return true;
    };

    var connect = function () {
      if (!ensureTerm()) { return; }
      var my = ++tgen;
      if (ws) { try { ws.close(); } catch (e) { /* déjà fermé */ } }
      tdone = false;
      flash(tMsg, "");
      tState_("", S.term_connecting);
      api("api/terminal/ticket", { json: {} }).then(function (t) {
        if (my !== tgen) { return; }
        var url = new URL(t.path, location.href);
        url.search = "t=" + encodeURIComponent(t.ticket);
        url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
        var opened = false, sock = ws = new WebSocket(url.href);
        sock.binaryType = "arraybuffer";
        sock.onopen = function () { opened = true; refit(); tctrl({ resize: [term.cols, term.rows] }); focusTerm(); };
        sock.onmessage = function (e) {
          if (typeof e.data === "string") {
            var c = JSON.parse(e.data);
            if (c.type === "hello") {
              tState_("running", S.term_connected);
              tWho.textContent = c.unix + "@" + c.host;
              if (c.reattached) { term.reset(); flash(tMsg, S.term_reattached); }
            } else if (c.type === "exit") { tdone = true; tState_("stopped", S.term_exited); }
            return;
          }
          term.write(new Uint8Array(e.data));
        };
        sock.onclose = function (e) {
          if (my !== tgen) { return; }
          var why = { 4001: S.term_elsewhere, 4401: S.term_denied, 4429: S.term_busy, 4503: S.term_unreachable }[e.code];
          if (!why && !opened) { why = S.term_unreachable; }
          if (!tdone) { tState_("crashed", S.term_disconnected); }
          if (why) { flash(tMsg, why, true); }
        };
      }).catch(function (e) { tState_("crashed", S.term_disconnected); flash(tMsg, errText(e), true); });
    };

    $("#term-clear").addEventListener("click", function () { if (term) { term.clear(); focusTerm(); } });
    $("#term-reconnect").addEventListener("click", connect);
    hooks.terminal = {
      show: function () {
        if (!ws || ws.readyState > 1) { connect(); }
        setTimeout(function () { refit(); focusTerm(); }, 60);
      },
      hide: function () { setFull(false); }
    };
  }

  // ── Comptes ──────────────────────────────────────────────────────────
  if (panels.accounts) {
    var accBody = $("#acc-body"), accMsg = $("#acc-msg");
    var loadAccounts = function () {
      api("api/accounts?" + new URLSearchParams({ q: $("#acc-q").value.trim() }).toString()).then(function (d) {
        flash(accMsg, "");
        accBody.textContent = "";
        d.users.forEach(function (u) {
          var tr = el("tr"), role = el("td");
          tr.appendChild(el("td", "", u.pseudo));
          tr.appendChild(el("td", "muted", u.email || "—"));
          tr.appendChild(el("td", "muted", day(u.created_at)));
          tr.appendChild(el("td", "muted", day(u.last_seen)));
          if (u.editable) {
            var sel = el("select", "inp");
            sel.setAttribute("aria-label", S.acc_role);
            d.roles.forEach(function (r) { var o = el("option", "", S.roles[r] || r); o.value = r; sel.appendChild(o); });
            sel.value = u.base_role;
            var before = u.base_role;
            sel.addEventListener("change", function () {
              var next = sel.value;
              sel.disabled = true;
              api("api/accounts/" + u.id + "/role", { json: { role: next } })
                .then(function () { before = next; flash(accMsg, ""); })
                .catch(function (e) { sel.value = before; flash(accMsg, errText(e), true); })
                .then(function () { sel.disabled = false; });
            });
            role.appendChild(sel);
          } else {
            role.appendChild(el("span", "pill", S.roles[u.base_role] || u.base_role));
          }
          if (u.banned) {
            role.appendChild(document.createTextNode(" "));
            role.appendChild(el("span", "pill crashed", S.roles.banned + " · " + (u.ban_until ? fmt(S.ban_until, { date: day(u.ban_until) }) : S.ban_permanent)));
          }
          tr.appendChild(role);
          if (F.accounts_ban) {
            var act = el("td", "ban-cell");
            if (u.can_ban && !u.banned) { act.appendChild(banBtn(u)); }
            if (u.can_ban && u.banned) { act.appendChild(unbanBtn(u)); }
            tr.appendChild(act);
          }
          accBody.appendChild(tr);
        });
      }).catch(function (e) { flash(accMsg, errText(e), true); });
    };
    // ── Bannissement (admin et propriétaire) : bouton, fenêtre de confirmation, historique filtrable ──
    var dlg = $("#ban-dlg"), banUser = null;
    function banBtn(u) {
      var b = el("button", "btn danger small", S.ban_btn); b.type = "button";
      b.addEventListener("click", function () {
        banUser = u;
        $("#ban-dlg-title").textContent = fmt(S.ban_title, { name: u.pseudo });
        $("#ban-dlg-sub").textContent = fmt(S.ban_sub, { role: S.roles[u.base_role] || u.base_role, date: day(u.created_at) });
        $("#ban-reason").selectedIndex = 0; $("#ban-comment").value = "";
        document.querySelector('input[name="ban-days"][value="30"]').checked = true;
        flash($("#ban-dlg-msg"), "");
        dlg.showModal(); $("#ban-reason").focus();
      });
      return b;
    }
    function unbanBtn(u) {
      var b = el("button", "btn ghost small", S.unban_btn); b.type = "button";
      b.addEventListener("click", function () {
        if (!window.confirm(fmt(S.ban_confirm_unban, { name: u.pseudo }))) { return; }
        b.disabled = true;
        api("api/accounts/" + u.id + "/unban", { json: {} })
          .then(function () { flash(accMsg, fmt(S.unban_done, { name: u.pseudo })); accMsg.classList.remove("err"); loadAccounts(); loadBans(); })
          .catch(function (e) { flash(accMsg, errText(e), true); b.disabled = false; });
      });
      return b;
    }
    if (dlg) {
      $("#ban-cancel").addEventListener("click", function () { dlg.close(); });
      $("#ban-form").addEventListener("submit", function (ev) {
        ev.preventDefault();
        if (!banUser) { return; }
        var go = $("#ban-confirm"), name = banUser.pseudo;
        go.disabled = true;
        api("api/accounts/" + banUser.id + "/ban", { json: {
          reason: $("#ban-reason").value, comment: $("#ban-comment").value.trim(),
          days: parseInt(document.querySelector('input[name="ban-days"]:checked').value, 10) } })
          .then(function () { dlg.close(); flash(accMsg, fmt(S.ban_done, { name: name })); accMsg.classList.remove("err"); loadAccounts(); loadBans(); })
          .catch(function (e) { flash($("#ban-dlg-msg"), errText(e), true); })
          .then(function () { go.disabled = false; });
      });
    }
    var hist = $("#ban-hist"), histBody = $("#ban-hist-body"), histMsg = $("#ban-hist-msg"), histCount = $("#ban-hist-count");
    var BF = hist ? { q: $("#bf-q"), reason: $("#bf-reason"), kind: $("#bf-kind"), status: $("#bf-status"), by: $("#bf-by"), since: $("#bf-since"), until: $("#bf-until") } : null;
    function dt(ts) { return ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "—"; }
    function loadBans() {
      if (!hist || !hist.open) { return; }
      var qs = new URLSearchParams();
      Object.keys(BF).forEach(function (k) { if (BF[k].value) { qs.set(k, BF[k].value); } });
      api("api/bans?" + qs.toString()).then(function (d) {
        flash(histMsg, "");
        var keep = BF.by.value;
        clear(BF.by); var all = el("option", "", BF.by.dataset.all || ""); all.value = "";
        BF.by.appendChild(all);
        d.by.forEach(function (n) { var o = el("option", "", n); o.value = n; BF.by.appendChild(o); });
        BF.by.value = keep;
        histCount.textContent = "· " + d.bans.length;
        histBody.textContent = "";
        if (!d.bans.length) {
          var tr0 = el("tr"), td0 = el("td", "muted", S.ban_hist_empty); td0.colSpan = 7; tr0.appendChild(td0); histBody.appendChild(tr0); return;
        }
        d.bans.forEach(function (b) {
          var tr = el("tr");
          tr.appendChild(el("td", "muted", dt(b.created_at)));
          tr.appendChild(el("td", "", b.pseudo));
          tr.appendChild(el("td", "", S.ban_reason[b.reason] || b.reason || "—"));
          var cm = el("td", "muted cut", b.comment || "—"); if (b.comment) { cm.title = b.comment; } tr.appendChild(cm);
          tr.appendChild(el("td", "muted", b.until ? fmt(S.ban_until, { date: day(b.until) }) : S.ban_permanent));
          tr.appendChild(el("td", "muted", b.by || "—"));
          var st = el("td"); st.appendChild(el("span", "pill " + (b.status === "active" ? "crashed" : b.status === "lifted" ? "lifted" : "stopped"), S.ban_status[b.status] || b.status));
          tr.appendChild(st);
          histBody.appendChild(tr);
        });
      }).catch(function (e) { flash(histMsg, errText(e), true); });
    }
    function clear(n) { while (n.firstChild) { n.removeChild(n.firstChild); } }
    if (hist) {
      BF.by.dataset.all = BF.by.options[0].textContent;
      hist.addEventListener("toggle", loadBans);
      var slow = debounce(loadBans, 300);
      Object.keys(BF).forEach(function (k) { BF[k].addEventListener(k === "q" ? "input" : "change", k === "q" ? slow : loadBans); });
      $("#bf-reset").addEventListener("click", function () { Object.keys(BF).forEach(function (k) { BF[k].value = ""; }); loadBans(); });
    }
    var guestBtn = $("#guest-purge"), guestInfo = $("#guest-count"), guestDays = 1, guestInactive = 0;
    var loadGuests = function () {
      api("api/guests").then(function (d) {
        if (!d.available) { guestInfo.textContent = S.guests_unavailable; if (guestBtn) { guestBtn.disabled = true; } return; }
        guestDays = d.days; guestInactive = d.inactive;
        guestInfo.textContent = fmt(S.guests_count, { total: d.total, inactive: d.inactive, days: d.days });
        if (guestBtn) { guestBtn.disabled = d.inactive === 0; }
      }).catch(function () { guestInfo.textContent = S.guests_unavailable; if (guestBtn) { guestBtn.disabled = true; } });
    };
    if (guestBtn) {
      guestBtn.addEventListener("click", function () {
        if (!window.confirm(fmt(S.confirm_purge_guests, { n: guestInactive, days: guestDays }))) { return; }
        guestBtn.disabled = true;
        api("api/guests/purge", { json: {} })
          .then(function (d) { flash(accMsg, fmt(S.guests_purged, { n: d.deleted })); accMsg.classList.remove("err"); loadGuests(); })
          .catch(function (e) { flash(accMsg, errText(e), true); loadGuests(); });
      });
    }
    hooks.accounts = { show: function () { loadAccounts(); loadGuests(); } };
    $("#acc-refresh").addEventListener("click", function () { loadAccounts(); loadGuests(); });
    $("#acc-q").addEventListener("input", debounce(loadAccounts, 300));
  }

  // ── Services et serveur (admin) ──────────────────────────────────────
  function unitAction(id, name, action) {
    if (action === "stop" && !window.confirm(fmt(S.confirm_stop, { name: name }))) { return; }
    var msg = $("#svc-msg"), row = $("#svc-units")._rows && $("#svc-units")._rows[id];
    if (row) { row.busyUntil = Date.now() + 6000; }
    flash(msg, S.working);
    api("api/services/" + encodeURIComponent(id) + "/" + action, { method: "POST", json: {} })
      .then(function (r) { flash(msg, r.deferred ? S.self_restart : ""); })
      .catch(function (e) { flash(msg, errText(e), true); });
  }
  if (panels.services) {
    var serverAction = function (action, ask) {
      if (!window.confirm(ask)) { return; }
      api("api/server/" + action, { method: "POST", json: {} })
        .then(function () { flash($("#svc-msg"), action === "restart" ? S.server_restarting : S.server_stopping); })
        .catch(function (e) { flash($("#svc-msg"), errText(e), true); });
    };
    $("#srv-restart").addEventListener("click", function () { serverAction("restart", S.confirm_restart_server); });
    $("#srv-stop").addEventListener("click", function () { serverAction("stop", S.confirm_stop_server); });

    // Mise à jour de PythonAnywhere : le serveur dépose la demande, un service root fait l'envoi, on suit son état
    var paBtn = $("#srv-pa"), paLine = $("#pa-status"), paTimer = null;
    var paRender = function (d) {
      var text = (S.pa_state && S.pa_state[d.state]) || "";
      if (d.state !== "unavailable" && d.state !== "idle") {
        if (d.version) { text += " · pa " + d.version; }
        if (d.at) { text += " · " + new Date(d.at * 1000).toLocaleString(); }
        if (d.msg && (d.state === "error" || d.state === "pending")) { text += " — " + d.msg; }
      }
      paLine.textContent = text;
      paLine.classList.toggle("err", d.state === "error" || d.state === "pending");
      paBtn.disabled = d.state === "running" || d.state === "unavailable";
    };
    var paPoll = function () {
      clearTimeout(paTimer);
      return api("api/pa/status").then(function (d) {
        paRender(d);
        if (d.state === "running" && current === "services") { paTimer = setTimeout(paPoll, 2000); }
      }).catch(function () { /* session ou réseau : le prochain affichage de l'onglet réessaie */ });
    };
    paBtn.addEventListener("click", function () {
      if (!window.confirm(S.pa_confirm)) { return; }
      paBtn.disabled = true;
      api("api/pa/update", { method: "POST", json: {} })
        .then(function () { flash($("#svc-msg"), S.pa_requested); paLine.textContent = S.pa_state.running; paTimer = setTimeout(paPoll, 1500); })
        .catch(function (e) { flash($("#svc-msg"), errText(e), true); paPoll(); });
    });

    // Dépôt GitHub : le serveur pousse lui-même (core/git_push.py) ; on suit son état
    var gitBtn = $("#srv-git"), gitLine = $("#git-status"), gitLink = $("#git-link"), gitTimer = null;
    var gitRender = function (d) {
      var text = (S.git_state && S.git_state[d.state]) || "";
      if (d.state === "unavailable") {
        text += " " + ((S.git_code && S.git_code[d.code]) || "");
        if (d.missing && d.missing.length) { text += " (" + d.missing.join(", ") + ")"; }
      } else if (d.state === "error") {
        text += " — " + ((S.git_code && S.git_code[d.code]) || "");
        if (d.msg && d.code === "other") { text += " " + d.msg; }
      }
      if (d.state === "ok" || d.state === "uptodate" || d.state === "error") {
        if (d.at) { text += " · " + new Date(d.at * 1000).toLocaleString(); }
        if (d.state === "ok") { text += " · +" + d.added + " ~" + d.modified + " −" + d.deleted; }
      }
      gitLine.textContent = text;
      gitLine.classList.toggle("err", d.state === "error" || d.state === "unavailable");
      if (d.sha && d.url && (d.state === "ok" || d.state === "uptodate")) {
        gitLink.textContent = d.sha;
        gitLink.href = d.url + "/commit/" + d.sha;
        gitLink.hidden = false;
      } else {
        gitLink.hidden = true;
      }
      gitBtn.disabled = d.state === "running" || d.state === "unavailable";
    };
    var gitPoll = function () {
      clearTimeout(gitTimer);
      return api("api/git/status").then(function (d) {
        gitRender(d);
        if (d.state === "running" && current === "services") { gitTimer = setTimeout(gitPoll, 2000); }
      }).catch(function () { /* session ou réseau : le prochain affichage de l'onglet réessaie */ });
    };
    if (gitBtn) {
      gitBtn.addEventListener("click", function () {
        if (!window.confirm(S.git_confirm)) { return; }
        gitBtn.disabled = true;
        api("api/git/push", { method: "POST", json: {} })
          .then(function () { flash($("#svc-msg"), S.git_requested); gitLine.textContent = S.git_state.running; gitLink.hidden = true; gitTimer = setTimeout(gitPoll, 1500); })
          .catch(function (e) { flash($("#svc-msg"), errText(e), true); gitPoll(); });
      });
    }
    // État internet : testé à l'ouverture de l'onglet et au bouton
    var netBtn = $("#net-run"), netIds = ["box", "dns", "internet", "tunnel", "pa"];
    var netRun = function () {
      if (netBtn.disabled) { return; }
      netBtn.disabled = true;
      $("#net-msg").textContent = S.net_testing;
      api("api/network").then(function (d) {
        netIds.forEach(function (id) {
          var cell = $("#net-" + id);
          cell.textContent = d[id] ? S.net_ok : S.net_fail;
          cell.classList.toggle("bad", !d[id]);
        });
        var key = !d.box ? "net_no_box" : !d.internet ? "net_no_internet" : !d.dns ? "net_no_dns" : (d.tunnel && d.pa) ? "net_all_ok" : "net_other";
        $("#net-msg").textContent = S[key];
      }).catch(function (e) { $("#net-msg").textContent = errText(e); })
        .then(function () { netBtn.disabled = false; });
    };
    netBtn.addEventListener("click", netRun);

    hooks.services = {
      show: function () { netRun(); paPoll(); if (gitBtn) { gitPoll(); } },
      hide: function () { clearTimeout(paTimer); clearTimeout(gitTimer); }
    };
  }

  // ── Fichiers (admin) ─────────────────────────────────────────────────
  if (panels.files) {
    var cwd = "", edPath = null;
    var body = $("#files-body"), msg = $("#files-msg"), crumbs = $("#crumbs");
    var join = function (a, b) { return a ? a + "/" + b : b; };

    var loadDir = function (path) {
      api("api/files?path=" + encodeURIComponent(path == null ? cwd : path)).then(function (d) {
        cwd = d.path;
        $("#file-btn").disabled = $("#new-btn").disabled = !d.writable;        // dossier en lecture seule (ex. la racine de la clé)
        crumbs.textContent = "";
        var root_btn = el("button", "", S.files_root); root_btn.type = "button";
        root_btn.addEventListener("click", function () { loadDir(""); });
        crumbs.appendChild(root_btn);
        var acc = "";
        d.path.split("/").filter(Boolean).forEach(function (seg) {
          acc = join(acc, seg);
          var target = acc;
          crumbs.appendChild(document.createTextNode("/"));
          var b = el("button", "", seg); b.type = "button";
          b.addEventListener("click", function () { loadDir(target); });
          crumbs.appendChild(b);
        });
        body.textContent = "";
        if (cwd) {
          var up = el("tr"), upCell = el("td"), upBtn = el("button", "linkbtn mono", "..");
          upBtn.type = "button";
          upBtn.addEventListener("click", function () { loadDir(cwd.split("/").slice(0, -1).join("/")); });
          upCell.appendChild(upBtn); up.appendChild(upCell); up.appendChild(el("td")); up.appendChild(el("td")); up.appendChild(el("td"));
          body.appendChild(up);
        }
        d.entries.forEach(function (f) {
          var path = join(cwd, f.name), tr = el("tr"), nameCell = el("td"), nb = el("button", "linkbtn mono", (f.dir ? "\uD83D\uDCC1 " : "") + f.name);
          nb.type = "button";
          nb.addEventListener("click", function () { if (f.dir) { loadDir(path); } else { openEditor(path); } });
          nameCell.appendChild(nb);
          if (f.ro) { nameCell.appendChild(document.createTextNode(" ")); nameCell.appendChild(el("span", "pill", S.readonly)); }
          tr.appendChild(nameCell);
          tr.appendChild(el("td", "muted", f.dir ? "\u2014" : bytes(f.size)));
          tr.appendChild(el("td", "muted", day(f.mtime)));
          var acts = el("div", "actions"), cell = el("td");
          if (!f.dir) {
            var e = el("button", "btn ghost small", f.ro ? S.view : S.edit); e.type = "button";
            e.addEventListener("click", function () { openEditor(path); });
            var dl = el("a", "btn ghost small", S.download); dl.href = "api/download?path=" + encodeURIComponent(path);
            acts.appendChild(e); acts.appendChild(dl);
          }
          var rm = el("button", "btn ghost small", S.del); rm.type = "button"; rm.hidden = !!f.ro;
          rm.addEventListener("click", function () {
            if (!window.confirm(fmt(S.confirm_delete, { name: path }))) { return; }
            api("api/file?path=" + encodeURIComponent(path), { method: "DELETE" })
              .then(function () { flash(msg, ""); loadDir(); }).catch(function (er) { flash(msg, errText(er), true); });
          });
          acts.appendChild(rm); cell.appendChild(acts); tr.appendChild(cell);
          body.appendChild(tr);
        });
      }).catch(function (e) { flash(msg, errText(e), true); });
    };

    var openEditor = function (path, fresh) {
      var ed = $("#editor");
      var open = function (text, readonly) {
        edPath = path; $("#ed-title").textContent = path + (readonly ? " (" + S.readonly + ")" : ""); $("#ed-text").value = text;
        $("#ed-text").readOnly = !!readonly; $("#ed-save").hidden = !!readonly;
        show(ed, true); ed.scrollIntoView({ block: "nearest" });
      };
      if (fresh) { open("", false); return; }
      api("api/file?path=" + encodeURIComponent(path)).then(function (d) { flash(msg, ""); open(d.content, d.readonly); })
        .catch(function (e) { flash(msg, errText(e), true); });
    };
    $("#ed-close").addEventListener("click", function () { show($("#editor"), false); edPath = null; });
    $("#ed-save").addEventListener("click", function () {
      if (edPath == null) { return; }
      api("api/file?path=" + encodeURIComponent(edPath), { method: "PUT", json: { content: $("#ed-text").value } })
        .then(function () { flash(msg, S.saved); loadDir(); }).catch(function (e) { flash(msg, errText(e), true); });
    });

    var upload = function (files, mode) {
      var fd = new FormData();
      fd.append("mode", mode); fd.append("dir", cwd);
      [].forEach.call(files, function (f) { fd.append("file", f); });
      flash(msg, S.uploading);
      api("api/upload", { form: fd }).then(function (d) { flash(msg, d.skipped ? fmt(S.uploaded_skipped, { n: d.count, s: d.skipped }) : fmt(S.uploaded, { n: d.count })); loadDir(); })
        .catch(function (e) { flash(msg, errText(e), true); });
    };
    var uploadZip = function (file) { if (window.confirm(S.confirm_zip)) { upload([file], "zip"); } };
    $("#zip-btn").addEventListener("click", function () { $("#zip-in").click(); });
    $("#file-btn").addEventListener("click", function () { $("#file-in").click(); });
    $("#zip-in").addEventListener("change", function () { if (this.files.length) { uploadZip(this.files[0]); } this.value = ""; });
    $("#file-in").addEventListener("change", function () { if (this.files.length) { upload(this.files, "file"); } this.value = ""; });
    $("#new-btn").addEventListener("click", function () {
      var name = (window.prompt(S.new_prompt) || "").trim();
      if (name && name.indexOf("/") < 0) { openEditor(join(cwd, name), true); }
    });
    var drop = $("#drop");
    ["dragenter", "dragover"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) {
      var fl = e.dataTransfer.files;
      if (!fl.length) { return; }
      if (fl.length === 1 && /\.zip$/i.test(fl[0].name)) { uploadZip(fl[0]); } else { upload(fl, "file"); }
    });
    hooks.files = { show: function () { loadDir(); } };
  }

  openTab((location.hash || "").slice(1) || "overview");
  pollStats();
})();
