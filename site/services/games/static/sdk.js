/* SDK des jeux : chargé par l'onglet de jeu avant le client.js du jeu. Le jeu écrit :

     GameHub.ready(function (game) { ... });

   game.root          élément où dessiner le jeu              game.me      {id, pseudo, role}
   game.lang          "fr", "en"...                           game.solo    vrai pour un jeu solo
   game.s             les textes du jeu dans la langue du joueur : {clé: texte}, lus dans lang/<langue>/games.json (s.<jeu>.client,
                      ou s.<jeu>.<mode> si le mode a son propre client_<mode>.js). Ne jamais écrire un texte en dur dans un jeu.
   game.players       joueurs de la partie (multijoueur)      game.id      identifiant du jeu
   game.on(k, fn)     reçoit un message du serveur (k) ; événements spéciaux : "players", "ended", "restart" (revanche lancée), "closed"
   game.send(k, d)    envoie un message aux règles du jeu (server.py > on_message)
   game.submitScore(n)  jeu solo : envoie un score, rend une promesse {ok, best}
   game.api(action, d)  appelle l'api.py du jeu (partie serveur d'un jeu hors ligne) ; rend une promesse (le JSON de la réponse)
   game.base          préfixe des URL du service (pour une image servie par api.py : game.base + url)
   game.mode          "solo" | "bot" | "local" | "online" : le mode dans lequel le jeu est lancé
   game.quit()        ferme l'onglet de jeu */
(function () {
  "use strict";
  var cfg = JSON.parse(document.getElementById("gh-cfg").textContent), T = cfg.t;
  var handlers = {}, readyFn = null, started = false, ended = false, ws = null, tries = 0;
  var statusEl = document.getElementById("gh-status"), rematchBtn = document.getElementById("gh-rematch");

  function say(text) { statusEl.textContent = text || ""; }
  function emit(k, d) {
    (handlers[k] || []).forEach(function (fn) { try { fn(d); } catch (e) { console.error(e); } });
  }
  function post(path, body) {
    return fetch(cfg.base + path, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": cfg.csrf, "X-Requested-With": "fetch" },
      body: JSON.stringify(body || {}) }).then(function (r) { return r.json(); });
  }
  function quit() {
    window.close();
    setTimeout(function () { location.href = cfg.back; }, 150);   // onglet non fermable : retour au hub
  }

  var game = {
    root: document.getElementById("game"), me: cfg.me, lang: cfg.lang, s: cfg.s || {}, id: cfg.game, room: cfg.room,
    solo: !cfg.room, mode: cfg.mode, players: [],
    on: function (k, fn) { (handlers[k] = handlers[k] || []).push(fn); },
    send: function (k, d) {
      if (ws && ws.readyState === 1) { ws.send(JSON.stringify({ t: "msg", k: k, d: d === undefined ? null : d })); }
    },
    submitScore: function (n) { return post("/api/scores/" + cfg.game, { score: n }); },
    api: function (action, body) { return post("/api/g/" + cfg.game + "/" + action, body); },
    base: cfg.base,
    icon: function (name) {                                                          // une icône commune du site (SVG en couleurs), en <img>
      var i = document.createElement("img"); i.src = "/_assets/core/icons/" + name + ".svg"; i.alt = ""; i.className = "ic"; return i;
    },
    file: function (name) { return cfg.base + "/files/" + cfg.game + "/" + name; },      // un fichier du dossier du jeu (ex. une image .svg)
    quit: quit
  };
  document.getElementById("gh-quit").addEventListener("click", quit);
  rematchBtn.addEventListener("click", function () {
    if (ws && ws.readyState === 1) { ws.send(JSON.stringify({ t: "rematch" })); rematchBtn.disabled = true; }
  });

  function begin() { started = true; if (readyFn) { readyFn(game); } }

  function connect() {
    say(tries ? T.reconnecting : T.connecting);
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + cfg.base + "/ws");
    ws.onopen = function () { ws.send(JSON.stringify({ t: "hello", game: cfg.game, room: cfg.room })); };
    ws.onmessage = function (e) {
      var m;
      try { m = JSON.parse(e.data); } catch (x) { return; }
      if (m.t === "joined") {
        tries = 0;
        say("");
        game.players = m.d.players;
        if (!started) { begin(); }
        emit("players", game.players);
      } else if (m.t === "players") { game.players = m.d; emit("players", m.d); }
      else if (m.t === "msg") { emit(m.k, m.d); }
      else if (m.t === "ended") {
        ended = true; say(T.ended); rematchBtn.hidden = false; rematchBtn.disabled = false; rematchBtn.textContent = T.rematch;
        emit("ended", m.d);
      } else if (m.t === "restart") { ended = false; rematchBtn.hidden = true; say(""); emit("restart", m.d); }
      else if (m.t === "rematch") {
        if (!m.d.ok) { say(T.rematch_none); rematchBtn.disabled = true; }
        else if (m.d.n > 0) { say(T.rematch_wait.replace("{n}", m.d.n).replace("{m}", m.d.of)); }
      }
    };
    ws.onclose = function (e) {
      if (e.code >= 4000) { ended = true; rematchBtn.hidden = true; say(T["closed_" + e.code] || T.lost); emit("closed", e.code); return; }
      if (ended) { return; }
      if (tries++ < 4) { setTimeout(connect, 1000 * tries); } else { say(T.lost); emit("closed", e.code); }
    };
  }

  window.GameHub = { ready: function (fn) { readyFn = fn; if (started) { fn(game); } } };
  if (game.solo) { setTimeout(begin, 0); } else { connect(); }
})();
