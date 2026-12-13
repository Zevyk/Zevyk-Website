(function () {
  "use strict";
  var body = document.body;
  var origin = body.dataset.origin || "";
  var csrf = body.dataset.csrf || "";

  /* ── Vérification, ouverture de session, puis iframe ── */
  var go = body.dataset.go || "/";
  var order = ["reach", "identity", "session", "load"];
  var steps = {};
  Array.prototype.forEach.call(document.querySelectorAll("#steps .st"), function (li) { steps[li.dataset.step] = li; });
  var idx = 0, since = Date.now(), ready = false, frame = null, lastAlive = Date.now();

  function mark(name, cls) { if (steps[name]) { steps[name].className = "st " + cls; } }
  // Le compteur de secondes prouve que la page n'est pas figée.
  var ticker = setInterval(function () {
    var li = steps[order[idx]];
    if (!li) { return; }
    var s = Math.floor((Date.now() - since) / 1000);
    li.querySelector(".sec").textContent = s >= 2 ? s + " s" : "";
  }, 1000);

  function next() {
    var li = steps[order[idx]];
    if (li) { li.querySelector(".sec").textContent = ""; }
    mark(order[idx], "done");
    idx += 1;
    since = Date.now();
    mark(order[idx], "run");
  }

  function fail(why) {
    clearInterval(ticker);
    mark(order[idx], "fail");
    setTimeout(function () {
      location.replace("/offline?why=" + encodeURIComponent(why));
    }, 900);
  }

  function timed(url, opts, ms) {
    var c = new AbortController();
    var id = setTimeout(function () { c.abort(); }, ms);
    opts.signal = c.signal;
    return fetch(url, opts).finally(function () { clearTimeout(id); });
  }

  // 1-2. Le serveur répond-il, et est-ce bien LUI ? Quand le tunnel est coupé, cloudflare renvoie quand même une
  // vraie page : un simple test de l'adresse passerait. On exige donc la réponse JSON de notre serveur
  // (cloudflare n'ajoute pas l'autorisation CORS de PythonAnywhere : le navigateur bloque sa page d'erreur).
  function check() {
    return timed(origin + "/_pa/health", { mode: "cors", cache: "no-store", credentials: "omit" }, 8000)
      .then(function (r) {
        if (!r.ok) { throw { why: "check" }; }
        next();
        return r.json();
      })
      .then(function (d) {
        if (!d || d.ok !== true || typeof d.sessions !== "number") { throw { why: "check" }; }
        next();
      });
  }

  // 3. Session : le visiteur déjà connecté (ou déjà invité) garde la sienne, sinon un invité est créé.
  function openSession() {
    return timed("/session", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ go: go })
    }, 10000).then(function (r) {
      if (r.status === 429) { throw { why: "limit" }; }
      if (r.status === 503) { throw { why: "offline" }; }
      if (r.status === 400) { throw { why: "cookies" }; }
      return r.json().then(function (d) {
        if (d && d.redirect) { location.href = d.redirect; return new Promise(function () {}); }
        if (!r.ok || !d || !d.entry) { throw { why: "check" }; }
        if (d.csrf) { csrf = d.csrf; }
        next();
        return d.entry;
      });
    });
  }

  // 4. L'iframe reste invisible tant que la page du serveur n'a pas envoyé « pa:ready » : une page d'erreur
  // de cloudflare ne peut pas le faire.
  function load(entry) {
    return new Promise(function (resolve, reject) {
      frame = document.createElement("iframe");
      frame.title = document.title;
      frame.setAttribute("allow", "clipboard-write; fullscreen");
      frame.referrerPolicy = "no-referrer";
      frame.src = entry;
      window.onPaReady = function () {
        if (ready) { return; }
        ready = true;
        clearInterval(ticker);
        mark("load", "done");
        body.classList.add("ready");
        // Arrivée par une adresse directe (/cloud/...) : l'iframe est déjà sur le bon chemin,
        // on remet l'adresse de la coque à « / » sans recharger.
        if (location.pathname !== "/") {
          try { history.replaceState(null, "", "/"); } catch (e) { /* ignore */ }
        }
        lastAlive = Date.now();
        resolve();
      };
      document.body.appendChild(frame);
      setTimeout(function () { reject({ why: "check" }); }, 25000);
    });
  }

  check().then(openSession).then(load).catch(function (e) { fail((e && e.why) || "check"); });

  // Réglages d'animation de CET appareil (désactivé, forcé, résultat du test de fluidité…). Le serveur maison change
  // d'adresse (trycloudflare) à chaque redémarrage : son localStorage repartirait de zéro. On les range donc ici,
  // sur l'adresse fixe de PythonAnywhere, et l'iframe les demande / les modifie par messages.
  var FX_KEYS = { off: 1, force: 1, slow: 1, t: 1, notified: 1, fps: 1 };
  function fxRead() {
    var d = {};
    Object.keys(FX_KEYS).forEach(function (k) {
      try { var v = localStorage.getItem("fx." + k); if (v !== null) { d[k] = v; } } catch (e) { /* ignore */ }
    });
    return d;
  }
  function fxWrite(key, value) {
    if (typeof key !== "string" || !Object.prototype.hasOwnProperty.call(FX_KEYS, key)) { return; }
    try {
      if (value === null) { localStorage.removeItem("fx." + key); }
      else if (typeof value === "string" && value.length <= 20) { localStorage.setItem("fx." + key, value); }
    } catch (e) { /* ignore */ }
  }

  // Le serveur maison parle à la coque (messages venant de SON iframe et de SON origine uniquement).
  window.addEventListener("message", function (e) {
    if (!origin || e.origin !== origin || !frame || e.source !== frame.contentWindow) { return; }
    if (!e.data || typeof e.data.type !== "string") { return; }
    switch (e.data.type) {
      case "pa:ready": if (window.onPaReady) { window.onPaReady(); } lastAlive = Date.now(); break;
      case "pa:alive": lastAlive = Date.now(); break;
      case "pa:expired": location.reload(); break;
      case "pa:account": location.href = "/account"; break;
      case "pa:fx-get": frame.contentWindow.postMessage({ type: "pa:fx", data: fxRead() }, origin); break;
      case "pa:fx-set": fxWrite(e.data.key, e.data.value); break;
      case "pa:logout":
        // Un vrai compte se déconnecte, puis l'accueil rouvre tout seul une session invité.
        var back = function () { location.href = "/"; };
        fetch("/logout", { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": csrf } }).then(back, back);
        break;
    }
  });

  // Plus de signe de vie du serveur (tunnel coupé en cours de route) : on repasse par la vérification.
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { lastAlive = Date.now(); } });
  setInterval(function () {
    if (ready && !document.hidden && Date.now() - lastAlive > 150000) { location.reload(); }
  }, 15000);
})();
