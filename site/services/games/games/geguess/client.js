// Quel pays ? : le navigateur n'affiche que ce que le serveur lui donne (api.py) ; la bonne réponse n'arrive qu'après le choix.
GameHub.ready(function (game) {
  "use strict";
  var T = game.s, NS = "http://www.w3.org/2000/svg";
  function tr(k, v) { var s = T[k] || k; for (var i in (v || {})) { s = s.split("{" + i + "}").join(v[i]); } return s; }
  var RN = null;
  try { RN = new Intl.DisplayNames([game.lang], { type: "region" }); } catch (e) { RN = null; }
  function regionName(c) {          // nom du pays dans la langue du joueur (le navigateur le connaît), sinon celui du serveur
    var n = null;
    try { n = RN && RN.of(String(c.c).toUpperCase()); } catch (e) { n = null; }
    return (n && n !== String(c.c).toUpperCase() ? n : c[game.lang]) || c.en;
  }
  function fmt(n) { return Number(n).toLocaleString(game.lang); }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function svgEl(tag, attrs) { var e = document.createElementNS(NS, tag); for (var k in (attrs || {})) { e.setAttribute(k, attrs[k]); } return e; }
  function norm(s) { return String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function btn(text, cls, fn) { var b = el("button", cls || "btn", text); b.type = "button"; b.addEventListener("click", fn); return b; }

  var root = el("div", "geo"), world = null, byCode = {}, names = {};
  var ui = null, vb = null, sel = null, phase = "idle", info = null, t0 = 0, timer = null, drag = null, justDragged = false, W = 1000, H = 394.4;
  game.root.appendChild(root);

  function clear() { stopTimer(); root.textContent = ""; ui = null; }
  function nameOf(code) { return names[code] || code; }
  function errText(r) { return tr(r && r.error && T["e_" + r.error] ? "e_" + r.error : "e_net"); }

  // ── Écrans simples (attente, erreur, intro, fin) ───────────────────
  function card(title, lines, buttons) {
    clear();
    var c = el("div", "geo-card");
    if (title) { c.appendChild(el("h1", "", title)); }
    (lines || []).forEach(function (l) { c.appendChild(typeof l === "string" ? el("p", "", l) : l); });
    if (buttons && buttons.length) { var a = el("div", "geo-actions"); buttons.forEach(function (b) { a.appendChild(b); }); c.appendChild(a); }
    root.appendChild(c);
    return c;
  }
  function problem(text, again) {
    card(tr("sorry"), [text], [btn(tr("retry"), "btn", again), btn(tr("quit"), "btn ghost", function () { game.quit(); })]);
  }

  // ── Carte du monde ─────────────────────────────────────────────────
  function loadWorld(tries) {
    card(tr("title"), [tr("loading")]);
    game.api("world").then(function (r) {
      if (r && r.warming) {
        if ((tries || 0) > 60) { return problem(tr("e_world_failed"), function () { loadWorld(0); }); }
        return setTimeout(function () { loadWorld((tries || 0) + 1); }, 3000);
      }
      if (!r || !r.countries) { return problem(errText(r), function () { loadWorld(0); }); }
      world = r; W = r.w; H = r.h;
      r.countries.forEach(function (c) { byCode[c.c] = c; names[c.c] = regionName(c); });
      intro();
    }).catch(function () { problem(tr("e_net"), function () { loadWorld(0); }); });
  }

  function intro() {
    game.api("prepare").catch(function () { /* pas grave : « Commencer » tirera la manche lui-même */ });
    card(tr("title"), [tr("intro", { of: world.rounds }), tr("points")],
      [btn(tr("start"), "btn", start), btn(tr("quit"), "btn ghost", function () { game.quit(); })]);
  }

  function start() {
    card(tr("title"), [tr("finding")]);
    game.api("start").then(function (r) {
      if (!r || !r.image) { return problem(errText(r), start); }
      build();
      setRound(r);
    }).catch(function () { problem(tr("e_net"), start); });
  }

  // ── Écran de jeu ───────────────────────────────────────────────────
  function build() {
    clear();
    ui = {};
    var top = el("div", "geo-top");
    top.appendChild(el("h1", "", tr("title")));
    ui.round = el("span", "geo-chip"); ui.score = el("span", "geo-chip"); ui.time = el("span", "geo-chip", "0:00");
    [ui.round, ui.score, ui.time].forEach(function (c) { top.appendChild(c); });
    var main = el("div", "geo-main");

    var photo = el("div", "geo-photo");
    ui.img = el("img", "geo-img"); ui.img.alt = tr("alt"); ui.img.hidden = true;
    ui.wait = el("div", "geo-wait", tr("wait"));
    ui.credit = el("div", "geo-credit"); ui.credit.hidden = true;
    [ui.img, ui.wait, ui.credit].forEach(function (x) { photo.appendChild(x); });
    ui.img.addEventListener("load", function () {
      ui.img.hidden = false; ui.wait.hidden = true;
      if (phase === "guess" && !timer) { t0 = Date.now(); startTimer(); game.api("ready", { round: info.round }); }       // le serveur lance son chrono à ce moment-là
    });
    ui.img.addEventListener("error", function () { ui.wait.hidden = false; ui.wait.textContent = tr("e_img"); });

    var side = el("div", "geo-side");
    side.appendChild(buildMap());
    side.appendChild(buildPanel());
    main.appendChild(photo); main.appendChild(side);
    root.appendChild(top); root.appendChild(main);
  }

  function buildMap() {
    var wrap = el("div", "geo-map"); ui.mapWrap = wrap;
    var svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": tr("click") });
    ui.paths = {};
    world.countries.forEach(function (c) {
      var p = svgEl("path", { d: c.d, "data-c": c.c, "class": "geo-c" });
      var t = svgEl("title"); t.textContent = names[c.c]; p.appendChild(t);
      svg.appendChild(p); ui.paths[c.c] = p;
    });
    ui.line = svgEl("line", { "class": "geo-line" }); ui.line.style.display = "none"; svg.appendChild(ui.line);
    ui.svg = svg; vb = { x: 0, y: 0, w: W, h: H };
    svg.addEventListener("wheel", function (e) { e.preventDefault(); var p = toSvg(e); zoomAt(e.deltaY < 0 ? 0.8 : 1.25, p.x, p.y); }, { passive: false });
    svg.addEventListener("pointerdown", function (e) { if (e.button === 0) { drag = { sx: e.clientX, sy: e.clientY, vx: vb.x, vy: vb.y, moved: false }; } });
    svg.addEventListener("pointermove", function (e) {
      if (!drag) { return; }
      var dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
      if (!drag.moved && Math.hypot(dx, dy) > 5) { drag.moved = true; try { svg.setPointerCapture(e.pointerId); } catch (x) { /* pas grave */ } }
      if (drag.moved) { var r = svg.getBoundingClientRect(); setVB(drag.vx - dx / r.width * vb.w, drag.vy - dy / r.height * vb.h, vb.w); }
    });
    function endDrag() { if (drag && drag.moved) { justDragged = true; setTimeout(function () { justDragged = false; }, 0); } drag = null; }
    svg.addEventListener("pointerup", endDrag); svg.addEventListener("pointercancel", endDrag);
    svg.addEventListener("click", function (e) {
      if (justDragged || phase !== "guess") { return; }
      var p = e.target.closest ? e.target.closest("path[data-c]") : null;
      if (p) { pick(p.getAttribute("data-c"), false); }
    });
    var zoom = el("div", "geo-zoom");
    [["+", "zin", function () { zoomAt(0.7, vb.x + vb.w / 2, vb.y + vb.h / 2); }], ["−", "zout", function () { zoomAt(1.4, vb.x + vb.w / 2, vb.y + vb.h / 2); }], ["", "zreset", function () { setVB(0, 0, W); }]]
      .forEach(function (d) { var b = btn(d[0], "", d[2]); if (!d[0]) { b.appendChild(game.icon("home")); } b.setAttribute("aria-label", tr(d[1])); b.title = tr(d[1]); zoom.appendChild(b); });
    wrap.appendChild(svg); wrap.appendChild(zoom); wrap.appendChild(el("span", "geo-hint", tr("click")));
    return wrap;
  }
  function setVB(x, y, w) {
    w = clamp(w, 25, W); var h = w * H / W;
    vb = { x: clamp(x, 0, W - w), y: clamp(y, 0, H - h), w: w, h: h };
    ui.svg.setAttribute("viewBox", vb.x + " " + vb.y + " " + vb.w + " " + vb.h);
  }
  function zoomAt(f, cx, cy) { var nw = clamp(vb.w * f, 25, W), k = nw / vb.w; setVB(cx - (cx - vb.x) * k, cy - (cy - vb.y) * k, nw); }
  function toSvg(e) { var r = ui.svg.getBoundingClientRect(); return { x: vb.x + (e.clientX - r.left) / r.width * vb.w, y: vb.y + (e.clientY - r.top) / r.height * vb.h }; }
  function focusOn(codes) {
    var x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    codes.forEach(function (c) {
      var p = ui.paths[c]; if (!p) { return; }
      var b = p.getBBox(); x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y); x1 = Math.max(x1, b.x + b.width); y1 = Math.max(y1, b.y + b.height);
    });
    if (x0 > x1) { return; }
    var w = Math.max((x1 - x0) * 1.7, (y1 - y0) * 1.7 * W / H, 45);
    setVB((x0 + x1) / 2 - w / 2, (y0 + y1) / 2 - w * H / W / 2, w);
  }

  function buildPanel() {
    var panel = el("div", "geo-panel");
    // choix du pays
    var g = el("div", "geo-inner"); ui.guessBox = g;
    var lab = el("label", "", tr("pick")); lab.setAttribute("for", "geo-q");
    var sw = el("div", "geo-search");
    ui.q = el("input"); ui.q.id = "geo-q"; ui.q.type = "text"; ui.q.autocomplete = "off"; ui.q.setAttribute("aria-label", tr("search")); ui.q.placeholder = tr("search");
    sw.appendChild(ui.q);
    ui.list = el("div", "geo-list"); ui.list.setAttribute("role", "listbox");
    ui.go = btn("", "btn geo-go", validate); ui.go.disabled = true;
    [lab, sw, ui.list, ui.go].forEach(function (x) { g.appendChild(x); });
    ui.q.addEventListener("input", renderList);
    ui.q.addEventListener("keydown", function (e) {
      if (e.key !== "Enter") { return; }
      e.preventDefault();
      var first = ui.list.querySelector(".geo-item");
      if (first && first.getAttribute("data-c") === sel) { validate(); } else if (first) { pick(first.getAttribute("data-c"), true); }
    });
    ui.list.addEventListener("click", function (e) { var b = e.target.closest ? e.target.closest(".geo-item") : null; if (b) { pick(b.getAttribute("data-c"), true); } });
    // révélation
    ui.revealBox = el("div", "geo-inner"); ui.revealBox.hidden = true;
    panel.appendChild(g); panel.appendChild(ui.revealBox);
    var collator = new Intl.Collator(game.lang);
    ui.sorted = Object.keys(names).sort(function (a, b) { return collator.compare(names[a], names[b]); });
    ui.search = {}; Object.keys(byCode).forEach(function (c) { ui.search[c] = norm(byCode[c].fr + " " + byCode[c].en + " " + c); });
    renderList();
    return panel;
  }

  function renderList() {
    var q = norm(ui.q.value.trim()), n = 0;
    ui.list.textContent = "";
    ui.sorted.forEach(function (c) {
      if (q && ui.search[c].indexOf(q) < 0) { return; }
      var b = el("button", "geo-item" + (c === sel ? " sel" : ""), names[c]); b.type = "button"; b.setAttribute("data-c", c); b.setAttribute("role", "option");
      b.setAttribute("aria-selected", c === sel ? "true" : "false"); ui.list.appendChild(b); n++;
    });
    if (!n) { ui.list.appendChild(el("div", "geo-empty", tr("none"))); }
  }

  function pick(code, fromList) {
    if (phase !== "guess" || !ui.paths[code]) { return; }
    if (sel && ui.paths[sel]) { ui.paths[sel].classList.remove("sel"); }
    sel = code;
    ui.paths[code].classList.add("sel"); ui.svg.insertBefore(ui.paths[code], ui.line);
    ui.go.disabled = false; ui.go.textContent = tr("validate", { n: names[code] });
    Array.prototype.forEach.call(ui.list.querySelectorAll(".geo-item"), function (b) {
      var on = b.getAttribute("data-c") === code; b.classList.toggle("sel", on); b.setAttribute("aria-selected", on ? "true" : "false");
      if (on && !fromList) { b.scrollIntoView({ block: "nearest" }); }
    });
    if (fromList) { focusOn([code]); }
  }

  // ── Une manche ─────────────────────────────────────────────────────
  function startTimer() { stopTimer(); tick(); timer = setInterval(tick, 500); }
  function stopTimer() { if (timer) { clearInterval(timer); timer = null; } }
  function tick() { var s = Math.max(0, Math.floor((Date.now() - t0) / 1000)); ui.time.textContent = Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2); }

  function setRound(r) {
    info = r; phase = "guess"; sel = null;
    ui.round.textContent = tr("round", { n: r.round, of: r.of }); ui.score.textContent = tr("score", { n: fmt(r.score) }); stopTimer(); ui.time.textContent = "0:00";
    ui.credit.hidden = true; ui.img.hidden = true; ui.wait.hidden = false; ui.wait.textContent = tr("wait");
    Object.keys(ui.paths).forEach(function (c) { ui.paths[c].setAttribute("class", "geo-c"); });
    ui.line.style.display = "none"; ui.mapWrap.classList.remove("is-reveal");
    ui.q.value = ""; renderList(); ui.go.disabled = true; ui.go.textContent = tr("click");
    ui.guessBox.hidden = false; ui.revealBox.hidden = true;
    setVB(0, 0, W);
    ui.img.src = game.base + r.image;
  }

  function validate() {
    if (phase !== "guess" || !sel) { return; }
    phase = "wait"; ui.go.disabled = true; stopTimer();
    game.api("guess", { country: sel }).then(function (r) {
      if (r && r.error === "no_game") { return problem(tr("e_game"), start); }
      if (!r || r.error) { phase = "guess"; ui.go.disabled = false; return problemInline(errText(r)); }
      reveal(r);
    }).catch(function () { phase = "guess"; ui.go.disabled = false; problemInline(tr("e_net")); });
  }
  function problemInline(text) { ui.go.textContent = text; }

  function reveal(r) {
    phase = "reveal";
    ui.score.textContent = tr("score", { n: fmt(r.score) });
    ui.mapWrap.classList.add("is-reveal");
    var codes = [r.correct];
    ui.paths[r.correct].classList.add("ok");
    if (!r.ok) {
      codes.push(r.guess); ui.paths[r.guess].classList.add("bad");
      var a = byCode[r.correct].pt, b = byCode[r.guess].pt;
      ui.line.setAttribute("x1", a[0]); ui.line.setAttribute("y1", a[1]); ui.line.setAttribute("x2", b[0]); ui.line.setAttribute("y2", b[1]); ui.line.style.display = "";
    }
    ui.svg.appendChild(ui.line);
    focusOn(codes);

    // crédit de la photo : obligatoire (CC BY-SA), donc toujours affiché à la révélation
    var c = r.credit || {}, bits = [];
    ui.credit.textContent = "";
    ui.credit.appendChild(el("strong", "", r.place || tr("unknown")));
    if (c.author) { bits.push(tr("photo") + " : " + c.author); }
    if (c.license) { bits.push(c.license); }
    if (c.source) { bits.push(c.source); }
    var small = el("small", "", bits.join(" · "));
    if (c.url && /^https:\/\//.test(c.url)) { var a2 = el("a", "", tr("source")); a2.href = c.url; a2.target = "_blank"; a2.rel = "noopener noreferrer"; small.appendChild(document.createTextNode(" · ")); small.appendChild(a2); }
    ui.credit.appendChild(small); ui.credit.hidden = false;

    var box = ui.revealBox; box.textContent = "";
    box.appendChild(el("h2", r.ok ? "geo-ok" : "geo-bad", r.ok ? tr("bravo") : (r.border || r.continent_ok || r.distance < 1500 ? tr("almost") : tr("miss"))));
    function row(k, v, cls) { var d = el("div", "geo-row"); d.appendChild(el("span", "", k)); d.appendChild(el("strong", cls || "", v)); box.appendChild(d); return d; }
    function pts(n) { return n > 0 ? "+" + fmt(n) : "0"; }
    if (!r.ok) { row(tr("yours"), nameOf(r.guess), "geo-bad"); }
    row(tr("right"), nameOf(r.correct), "geo-ok");
    box.appendChild(el("hr", "geo-sep"));
    row(tr("b_dist") + (r.ok ? "" : " (≈ " + fmt(r.distance) + " km)"), pts(r.distance_pts), r.distance_pts > 0 ? "" : "geo-miss");
    row(tr("b_cont", { n: T["cont_" + r.continent] || "?" }), pts(r.continent_pts), r.continent_pts > 0 ? "geo-ok" : "geo-miss");
    if (r.ok) { row(tr("b_country"), pts(r.country_pts), "geo-ok"); row(tr("b_speed", { s: r.seconds }), pts(r.speed_pts), r.speed_pts > 0 ? "geo-ok" : "geo-miss"); } else { row(tr("b_border"), pts(r.border_pts), r.border_pts > 0 ? "geo-ok" : "geo-miss"); }
    box.appendChild(el("hr", "geo-sep"));
    row(tr("total_round"), "+" + fmt(r.points));
    box.appendChild(btn(r.round >= r.of ? tr("result") : tr("next"), "btn geo-go", next));
    ui.guessBox.hidden = true; box.hidden = false;
    box.querySelector("button").focus();
  }

  function next() {
    var b = ui.revealBox.querySelector("button"); if (b) { b.disabled = true; b.textContent = tr("finding"); }
    game.api("next").then(function (r) {
      if (r && r.final) { return final(r); }
      if (r && r.error === "no_game") { return problem(tr("e_game"), start); }
      if (!r || !r.image) { if (b) { b.disabled = false; b.textContent = tr("retry"); } return; }
      setRound(r);
    }).catch(function () { if (b) { b.disabled = false; b.textContent = tr("retry"); } });
  }

  function final(r) {
    var lines = [el("p", "geo-big", tr("total", { n: fmt(r.score) }))];
    if (r.best != null) { lines.push(tr("best", { n: fmt(r.best) })); }
    var list = el("div", "geo-res");
    r.results.forEach(function (x, i) {
      var d = el("div", "geo-row"); d.appendChild(el("span", "", (i + 1) + ". " + nameOf(x.c) + (x.ok ? "" : " (" + nameOf(x.g) + ")")));
      d.appendChild(el("strong", x.ok ? "geo-ok" : "geo-bad", "+" + fmt(x.points))); list.appendChild(d);
    });
    lines.push(list);
    game.api("prepare").catch(function () { /* idem */ });
    card(tr("final"), lines, [btn(tr("again"), "btn", start), btn(tr("quit"), "btn ghost", function () { game.quit(); })]);
  }

  loadWorld(0);
});
