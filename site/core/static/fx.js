(function () {
  // Fonds animés des thèmes saisonniers : applique le choix de l'appareil, et en mode « auto » du compte
  // mesure la fluidité pour couper l'animation si l'appareil peine.
  var fx = document.querySelector(".fx");
  if (!fx || !window.fxStore) { return; }

  // Seuil : sous 60 images/s l'animation est coupée. Une mesure ne tombe jamais pile sur 60 (59,9 sur un écran
  // 60 Hz, un peu moins au moindre à-coup) : on garde donc une petite marge, sinon un écran 60 Hz sauterait au hasard.
  var DAY = 86400000, RETEST = 7 * DAY, MIN_FPS = 60, TOLERANCE = 0.92, SPAN = 2000;
  var LIMIT = MIN_FPS * TOLERANCE;
  var store = window.fxStore;
  function get(k) { return store.get(k); }
  function set(k, v) { store.set(k, v); }
  function still(on) { fx.classList.toggle("fx-still", on); }
  function ready() { fx.classList.add("fx-ready"); }           // les particules n'apparaissent qu'une fois le réglage connu

  function run() {
    if (get("off") === "1") { still(true); return; }              // désactivé sur cet appareil (menu du pseudo)
    if (fx.dataset.mode !== "auto") { ready(); return; }          // « forcées » sur le compte : jamais de test
    if (get("force") === "1") { ready(); return; }                // forcé sur cet appareil (pas sur le compte)
    if (window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches) { ready(); return; }   // déjà figé par le CSS

    var last = parseInt(get("t") || "0", 10);
    var fps = parseFloat(get("fps") || "");
    if (last && fps > 0 && Date.now() - last < RETEST) {          // résultat récent : on ne remesure pas à chaque page
      var slow = fps < LIMIT;                                     // jugé avec le seuil actuel, pas celui du jour de la mesure
      if (get("slow") !== (slow ? "1" : "0")) { set("slow", slow ? "1" : "0"); }
      if (slow) { still(true); } else { ready(); }
      return;
    }

    function toast() {
      var box = document.createElement("div");
      box.className = "fx-toast";
      box.setAttribute("role", "status");
      var msg = document.createElement("span");
      msg.textContent = fx.dataset.msg || "";
      var timer = null;
      function close() { clearTimeout(timer); if (box.parentNode) { box.parentNode.removeChild(box); } }
      function button(label, cls, onclick) {
        var b = document.createElement("button");
        b.type = "button"; b.className = cls; b.textContent = label;
        b.addEventListener("click", onclick);
        return b;
      }
      box.appendChild(msg);
      box.appendChild(button(fx.dataset.force || "", "btn", function () { set("force", "1"); still(false); ready(); close(); }));
      box.appendChild(button(fx.dataset.keep || "", "btn ghost", close));
      document.body.appendChild(box);
      timer = setTimeout(close, 5000);
    }

    function done(measured) {
      var slow = measured < LIMIT;
      set("t", String(Date.now()));
      set("fps", measured.toFixed(1));
      set("slow", slow ? "1" : "0");
      if (!slow) { return; }
      still(true);
      if (get("notified") !== "1") { set("notified", "1"); toast(); }   // une seule fois par appareil
    }

    // Mesure sur ~2 s d'images réelles, animation visible, onglet visible, après le chargement (qui fausserait le résultat)
    function measure() {
      var frames = 0, t0 = 0, aborted = false;
      function onHide() { if (document.hidden) { aborted = true; document.removeEventListener("visibilitychange", onHide); wait(); } }
      function tick(ts) {
        if (aborted) { return; }
        if (!t0) { t0 = ts; }
        frames++;
        if (ts - t0 >= SPAN) {
          document.removeEventListener("visibilitychange", onHide);
          done((frames - 1) * 1000 / (ts - t0));
        } else { requestAnimationFrame(tick); }
      }
      document.addEventListener("visibilitychange", onHide);
      requestAnimationFrame(tick);
    }
    function wait() {
      if (document.hidden) {
        var h = function () { if (!document.hidden) { document.removeEventListener("visibilitychange", h); setTimeout(measure, 300); } };
        document.addEventListener("visibilitychange", h);
      } else { setTimeout(measure, 300); }
    }
    ready();                                                      // on mesure l'animation réelle : elle doit tourner
    if (document.readyState === "complete") { wait(); } else { window.addEventListener("load", wait); }
  }

  store.ready(run);                                               // réglages de l'appareil reçus de la coque PA
})();
