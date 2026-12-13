(function () {
  // Menu du pseudo : on retient s'il est ouvert, pour qu'il ne se referme pas quand un réglage recharge la page.
  var menu = document.getElementById("usermenu");
  if (menu) {
    try { if (sessionStorage.getItem("menuOpen") === "1") { menu.open = true; } } catch (e) {}
    menu.addEventListener("toggle", function () {
      try { sessionStorage.setItem("menuOpen", menu.open ? "1" : "0"); } catch (e) {}
    });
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
