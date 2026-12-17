(function () {
  // Menu du pseudo (réglages rapides). Il se referme tout seul : au bout de IDLE ms sans toucher à la sidebar, dès qu'on
  // touche ailleurs, avec la touche Échap, et quand la sidebar se ferme (téléphone). On retient qu'il est ouvert pour qu'il
  // ne se referme pas quand un réglage recharge la page ; changer de service, lui, le referme.
  var menu = document.getElementById("usermenu");
  if (menu) {
    var IDLE = 12000, timer = 0, body = document.body, was = body.classList.contains("sidebar-open");
    var closeMenu = function () { clearTimeout(timer); menu.open = false; };
    var arm = function () { clearTimeout(timer); if (menu.open) { timer = setTimeout(closeMenu, IDLE); } };
    try { if (sessionStorage.getItem("menuOpen") === "1") { menu.open = true; } } catch (e) {}
    menu.addEventListener("toggle", function () {
      try { sessionStorage.setItem("menuOpen", menu.open ? "1" : "0"); } catch (e) {}
      arm();
    });
    ["pointerdown", "keydown", "input", "change", "focusin", "wheel", "touchstart"].forEach(function (ev) {
      menu.addEventListener(ev, arm, { passive: true });
    });
    document.addEventListener("pointerdown", function (e) { if (menu.open && !menu.contains(e.target)) { closeMenu(); } }, true);
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && menu.open) { closeMenu(); } });
    document.addEventListener("click", function (e) {
      if (e.target.closest && e.target.closest("a.nav-item")) { try { sessionStorage.setItem("menuOpen", "0"); } catch (err) {} }
    });
    new MutationObserver(function () {                      // la sidebar se ferme (téléphone) : le menu aussi
      var now = body.classList.contains("sidebar-open");
      if (was && !now) { closeMenu(); }
      was = now;
    }).observe(body, { attributes: true, attributeFilter: ["class"] });
    arm();
  }

  // Animations de fond : activer / désactiver pour CET appareil seulement. Rangé dans la coque PythonAnywhere
  // (voir fxstore.js), donc conservé quand le serveur maison change d'adresse.
  var btn = document.getElementById("fx-device");
  var store = window.fxStore;
  if (!btn || !store) { return; }
  function get(k) { return store.get(k); }

  // coupé : choix de l'utilisateur, ou coupé tout seul par le test de fluidité (sauf s'il a forcé l'animation)
  function disabled() { return get("off") === "1" || (get("force") !== "1" && get("slow") === "1"); }
  function paint() {
    var off = disabled();
    btn.textContent = off ? btn.dataset.enable : btn.dataset.disable;
    btn.setAttribute("aria-checked", off ? "false" : "true");
  }
  btn.addEventListener("click", function () {
    var fx = document.querySelector(".fx");
    if (disabled()) {
      store.del("off"); store.set("force", "1");        // activer = aussi quand le test l'avait jugé trop lent
      if (fx) { fx.classList.remove("fx-still"); fx.classList.add("fx-ready"); }
    } else {
      store.set("off", "1"); store.del("force");
      if (fx) { fx.classList.add("fx-still"); }
    }
    paint();
  });
  store.ready(paint);
})();
