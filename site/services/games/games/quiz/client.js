// Quiz : le navigateur n'affiche que ce que le serveur lui donne (api.py) ; la bonne réponse n'arrive qu'après le choix.
GameHub.ready(function (game) {
  "use strict";
  var EN = {
    title: "Quiz", intro: "Multiple-choice questions on every subject. Pick a category, a difficulty, how many questions and, if you want a challenge, a timer.",
    cat: "Category", all_cats: "All categories", diff: "Difficulty", d_any: "Any", d_easy: "Easy", d_medium: "Medium", d_hard: "Hard",
    count: "Number of questions", timer: "Timer per question", t_none: "No timer", t_s: "{n} s", start: "Start", quit: "Quit", again: "Play again", retry: "Try again",
    loading: "Looking for questions… (it can take a few seconds)", points: "Easy 100 points, medium 150, hard 200. With a timer, answering fast adds up to 50 % more.",
    qn: "Question {n} / {of}", score: "Score {n}", next: "Next question", result: "See the result", skip: "Skip", left: "{n} s",
    ok: "Correct!", bad: "Wrong", timeout: "Time's up", skipped: "Skipped", pts: "+{n} points", speed: "including {n} for speed",
    en_note: "Not translated", tr_note: "The questions are translated automatically and may contain mistakes.",
    final: "Game over", total: "{n} points", correct_of: "{a} correct out of {b}", best: "Your best: {n}", missed: "To review", right: "Answer: {a}", mine: "You said: {a}",
    credits: "Questions: Open Trivia DB (CC BY-SA 4.0).", credits_tr: " Automatic translation: Lingva, MyMemory or Argos Translate.", sorry: "Something went wrong.",
    e_busy: "Slow down a little, then try again.", e_net: "The question service did not answer. Try again in a moment.",
    e_no_questions: "Not enough questions for this choice. Try another category or difficulty.", e_game: "The game was interrupted. Start a new one.", e_bad_request: "The game was interrupted. Start a new one."
  };
  var FR = {
    title: "Quiz", intro: "Des QCM sur tous les sujets. Choisis une catégorie, une difficulté, le nombre de questions et, si tu veux du défi, un chrono.",
    cat: "Catégorie", all_cats: "Toutes les catégories", diff: "Difficulté", d_any: "Toutes", d_easy: "Facile", d_medium: "Moyenne", d_hard: "Difficile",
    count: "Nombre de questions", timer: "Chrono par question", t_none: "Sans chrono", t_s: "{n} s", start: "Commencer", quit: "Quitter", again: "Rejouer", retry: "Réessayer",
    loading: "Recherche des questions… (ça peut prendre quelques secondes)", points: "Facile 100 points, moyenne 150, difficile 200. Avec un chrono, répondre vite ajoute jusqu'à 50 % de plus.",
    qn: "Question {n} / {of}", score: "Score {n}", next: "Question suivante", result: "Voir le résultat", skip: "Passer", left: "{n} s",
    ok: "Bonne réponse !", bad: "Raté", timeout: "Temps écoulé", skipped: "Question passée", pts: "+{n} points", speed: "dont {n} de rapidité",
    en_note: "Non traduite", tr_note: "Les questions sont traduites automatiquement : elles peuvent contenir des erreurs.",
    final: "Partie terminée", total: "{n} points", correct_of: "{a} bonne(s) réponse(s) sur {b}", best: "Ton meilleur score : {n}", missed: "À revoir", right: "Réponse : {a}", mine: "Ta réponse : {a}",
    credits: "Questions : Open Trivia DB (CC BY-SA 4.0).", credits_tr: " Traduction automatique : Lingva, MyMemory ou Argos Translate.", sorry: "Une erreur est survenue.",
    e_busy: "Doucement, réessaie dans un instant.", e_net: "Le service de questions ne répond pas. Réessaie dans un instant.",
    e_no_questions: "Pas assez de questions pour ce choix. Essaie une autre catégorie ou difficulté.", e_game: "La partie a été interrompue. Lance-en une nouvelle.", e_bad_request: "La partie a été interrompue. Lance-en une nouvelle."
  };
  var T = game.lang === "fr" ? FR : EN, KEY = "quiz.settings";
  function tr(k, v) { var s = T[k] || EN[k] || k; for (var i in (v || {})) { s = s.split("{" + i + "}").join(v[i]); } return s; }
  function fmt(n) { return Number(n).toLocaleString(game.lang === "fr" ? "fr-FR" : "en-US"); }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function btn(text, cls, fn) { var b = el("button", cls || "btn", text); b.type = "button"; b.addEventListener("click", fn); return b; }
  function errText(r) { return tr(r && r.error && T["e_" + r.error] ? "e_" + r.error : "e_net"); }

  var root = el("div", "qz"), cfg = null, choice = null, cur = null, ui = null, phase = "idle", tick = null, t0 = 0, translated = false;
  game.root.appendChild(root);
  document.addEventListener("keydown", onKey);

  function load() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(choice)); } catch (e) { /* stockage refusé : pas grave */ } }
  function stopTimer() { if (tick) { clearInterval(tick); tick = null; } }
  function clear() { stopTimer(); root.textContent = ""; ui = null; }

  function card(title, lines, buttons) {
    clear(); phase = "idle";
    var c = el("div", "qz-card");
    if (title) { c.appendChild(el("h1", "", title)); }
    (lines || []).forEach(function (l) { c.appendChild(typeof l === "string" ? el("p", "", l) : l); });
    if (buttons && buttons.length) { var a = el("div", "qz-actions"); buttons.forEach(function (b) { a.appendChild(b); }); c.appendChild(a); }
    root.appendChild(c);
    return c;
  }
  function problem(text, again) {
    card(tr("sorry"), [text], [btn(tr("retry"), "btn", again), btn(tr("quit"), "btn ghost", function () { game.quit(); })]);
  }

  // ── Réglages ───────────────────────────────────────────────────────
  function boot() {
    card(tr("title"), [tr("loading")]);
    game.api("config").then(function (r) {
      if (!r || !r.categories) { return problem(errText(r), boot); }
      cfg = r; translated = !!r.translated;
      var s = load(), ids = [0].concat(r.categories.map(function (c) { return c.id; }));
      choice = {
        category: ids.indexOf(s.category) >= 0 ? s.category : 0,
        difficulty: r.difficulties.indexOf(s.difficulty) >= 0 ? s.difficulty : "any",
        count: r.counts.indexOf(s.count) >= 0 ? s.count : 10,
        timer: r.timers.indexOf(s.timer) >= 0 ? s.timer : 0
      };
      setup();
    }).catch(function () { problem(tr("e_net"), boot); });
  }

  function chips(label, values, current, text, set) {
    var box = el("div", "qz-field"), row = el("div", "qz-chips");
    box.appendChild(el("label", "", label));
    values.forEach(function (v) {
      var b = btn(text(v), "qz-chip" + (v === current ? " on" : ""), function () {
        set(v); Array.prototype.forEach.call(row.children, function (c) { c.classList.remove("on"); c.setAttribute("aria-pressed", "false"); });
        b.classList.add("on"); b.setAttribute("aria-pressed", "true");
      });
      b.setAttribute("aria-pressed", v === current ? "true" : "false");
      row.appendChild(b);
    });
    box.appendChild(row);
    return box;
  }

  function setup() {
    var form = el("div", "qz-form");
    var cat = el("div", "qz-field"), sel = el("select", "qz-select"), id = "qz-cat";
    var lab = el("label", "", tr("cat")); lab.htmlFor = id; sel.id = id;
    [{ id: 0, name: tr("all_cats") }].concat(cfg.categories).forEach(function (c) {
      var o = el("option", "", c.name); o.value = String(c.id); if (c.id === choice.category) { o.selected = true; } sel.appendChild(o);
    });
    sel.addEventListener("change", function () { choice.category = parseInt(sel.value, 10); });
    cat.appendChild(lab); cat.appendChild(sel); form.appendChild(cat);
    form.appendChild(chips(tr("diff"), cfg.difficulties, choice.difficulty, function (v) { return tr("d_" + v); }, function (v) { choice.difficulty = v; }));
    form.appendChild(chips(tr("count"), cfg.counts, choice.count, String, function (v) { choice.count = v; }));
    form.appendChild(chips(tr("timer"), cfg.timers, choice.timer, function (v) { return v ? tr("t_s", { n: v }) : tr("t_none"); }, function (v) { choice.timer = v; }));
    var lines = [tr("intro"), form, el("p", "qz-muted", tr("points"))];
    if (translated) { lines.push(el("p", "qz-muted", tr("tr_note"))); }
    card(tr("title"), lines, [btn(tr("start"), "btn", start), btn(tr("quit"), "btn ghost", function () { game.quit(); })]);
  }

  function start() {
    save();
    card(tr("title"), [tr("loading")]);
    game.api("start", choice).then(function (r) {
      if (!r || !r.q) { return problem(errText(r), start); }
      build(); show(r);
    }).catch(function () { problem(tr("e_net"), start); });
  }

  // ── Une question ───────────────────────────────────────────────────
  function build() {
    clear();
    ui = {};
    var top = el("div", "qz-top");
    top.appendChild(el("h1", "", tr("title")));
    ui.n = el("span", "qz-chip-info"); ui.score = el("span", "qz-chip-info");
    top.appendChild(ui.n); top.appendChild(ui.score);
    ui.meta = el("div", "qz-meta");
    ui.bar = el("div", "qz-bar"); ui.fill = el("div", "qz-fill"); ui.bar.appendChild(ui.fill); ui.left = el("span", "qz-left");
    ui.barRow = el("div", "qz-barrow"); ui.barRow.appendChild(ui.bar); ui.barRow.appendChild(ui.left);
    ui.q = el("h2", "qz-q"); ui.q.setAttribute("aria-live", "polite");
    ui.list = el("div", "qz-answers");
    ui.after = el("div", "qz-after"); ui.after.setAttribute("aria-live", "polite");
    [top, ui.meta, ui.barRow, ui.q, ui.list, ui.after].forEach(function (x) { root.appendChild(x); });
  }

  function show(q) {
    cur = q; phase = "asking";
    ui.n.textContent = tr("qn", { n: q.n, of: q.of }); ui.score.textContent = tr("score", { n: fmt(q.score) });
    ui.meta.textContent = "";
    ui.meta.appendChild(el("span", "qz-tag", q.cat)); ui.meta.appendChild(el("span", "qz-tag d-" + q.diff, tr("d_" + q.diff)));
    if (q.en) { ui.meta.appendChild(el("span", "qz-tag warn", tr("en_note"))); }
    ui.q.textContent = q.q; ui.after.textContent = ""; ui.list.textContent = "";
    ui.btns = q.choices.map(function (c, i) {
      var b = el("button", "qz-ans"); b.type = "button";
      b.appendChild(el("span", "qz-key", String(i + 1))); b.appendChild(el("span", "qz-txt", c));
      b.addEventListener("click", function () { answer(i, false); });
      ui.list.appendChild(b);
      return b;
    });
    var sk = btn(tr("skip"), "btn ghost qz-skip", function () { answer(null, false); });
    ui.skip = sk; ui.list.appendChild(sk);
    ui.barRow.hidden = !q.timer;
    ui.fill.style.width = "100%"; ui.fill.classList.remove("low");
    if (q.timer) { startTimer(q.timer, q.n); }
    game.api("ready", { n: q.n }).catch(function () { /* pas grave : le chrono serveur part à l'envoi */ });                                         // le serveur lance son chrono à ce moment-là
  }

  function startTimer(secs, n) {
    stopTimer(); t0 = Date.now();
    function paint() {
      var left = Math.max(0, secs - (Date.now() - t0) / 1000);
      ui.fill.style.width = (left / secs * 100) + "%";
      ui.fill.classList.toggle("low", left <= 5);
      ui.left.textContent = tr("left", { n: Math.ceil(left) });
      if (left <= 0 && phase === "asking" && cur && cur.n === n) { stopTimer(); answer(null, true); }
    }
    paint(); tick = setInterval(paint, 100);
  }

  function lock() { stopTimer(); ui.btns.forEach(function (b) { b.disabled = true; }); ui.skip.disabled = true; }

  function answer(i, timeout) {
    if (phase !== "asking") { return; }
    phase = "sending"; lock();
    send(i, timeout);
  }
  function send(i, timeout) {
    game.api("answer", { n: cur.n, choice: i, timeout: !!timeout }).then(function (r) {
      if (!r || r.right == null) { return retryBar(errText(r), function () { send(i, timeout); }); }
      reveal(i, r);
    }).catch(function () { retryBar(tr("e_net"), function () { send(i, timeout); }); });
  }
  function retryBar(text, fn) {
    ui.after.textContent = "";
    ui.after.appendChild(el("p", "qz-bad", text));
    ui.after.appendChild(btn(tr("retry"), "btn", fn));
  }

  function reveal(i, r) {
    phase = "revealed";
    ui.btns.forEach(function (b, k) { if (k === r.right) { b.classList.add("ok"); } else if (k === i) { b.classList.add("bad"); } });
    ui.score.textContent = tr("score", { n: fmt(r.score) });
    ui.after.textContent = "";
    var head = el("h3", r.ok ? "qz-okt" : "qz-bad", r.ok ? tr("ok") : tr(r.timeout ? "timeout" : (r.skipped ? "skipped" : "bad")));
    ui.after.appendChild(head);
    if (r.ok) { ui.after.appendChild(el("p", "", tr("pts", { n: r.points }) + (r.speed ? " (" + tr("speed", { n: r.speed }) + ")" : ""))); }
    else { ui.after.appendChild(el("p", "", tr("right", { a: cur.choices[r.right] }))); }
    var last = r.n >= r.of, go = btn(last ? tr("result") : tr("next"), "btn qz-go", function () { next(r.n + 1); });
    ui.after.appendChild(go);
    go.focus();
  }

  function next(n) {
    if (phase !== "revealed") { return; }
    phase = "loading";
    game.api("next", { n: n }).then(function (r) {
      if (r && r.final) { return finish(r); }
      if (!r || !r.q) { phase = "revealed"; return retryBar(errText(r), function () { next(n); }); }
      show(r);
    }).catch(function () { phase = "revealed"; retryBar(tr("e_net"), function () { next(n); }); });
  }

  function onKey(e) {
    if (!root.isConnected) { document.removeEventListener("keydown", onKey); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) { return; }
    if (phase === "asking" && /^[1-4]$/.test(e.key) && ui && ui.btns[+e.key - 1]) { e.preventDefault(); answer(+e.key - 1, false); }
  }

  // ── Fin de partie ──────────────────────────────────────────────────
  function finish(r) {
    var lines = [el("div", "qz-big", tr("total", { n: fmt(r.score) })), tr("correct_of", { a: r.correct, b: r.total })];
    if (r.best != null) { lines.push(tr("best", { n: fmt(r.best) })); }
    if (r.missed && r.missed.length) {
      var box = el("div", "qz-missed"); box.appendChild(el("h2", "", tr("missed")));
      r.missed.forEach(function (m) {
        var it = el("div", "qz-miss"); it.appendChild(el("strong", "", m.q));
        if (m.mine) { it.appendChild(el("span", "qz-bad", tr("mine", { a: m.mine }))); }
        it.appendChild(el("span", "qz-okt", tr("right", { a: m.right })));
        box.appendChild(it);
      });
      lines.push(box);
    }
    lines.push(el("p", "qz-muted", tr("credits") + (translated ? tr("credits_tr") : "")));
    card(tr("final"), lines, [btn(tr("again"), "btn", setup), btn(tr("quit"), "btn ghost", function () { game.quit(); })]);
  }

  boot();
});
