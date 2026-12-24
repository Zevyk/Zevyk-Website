(function () {
  var body = document.body;
  var paOrigin = body.dataset.paOrigin || "";
  var paUrl = body.dataset.paUrl || "/";

  // Icônes SVG pour les écrans construits en JavaScript (les pages du serveur utilisent {{ icon('nom') }}).
  // Zevyk.icon("close") → core/static/icons/close.svg ; Zevyk.asset("cloud", "icons/folder.svg") → static/ d'un service.
  function iconImg(url, cls) {
    var i = document.createElement("img");
    i.src = url; i.alt = ""; i.className = "ic" + (cls ? " " + cls : ""); i.draggable = false; i.setAttribute("aria-hidden", "true");
    return i;
  }
  window.Zevyk = {
    icon: function (name, cls) { return iconImg("/_assets/core/icons/" + name + ".svg", cls); },
    asset: function (service, path, cls) { return iconImg("/_assets/" + service + "/" + path, cls); },
    // Texte de langue sans le symbole qui le précède (« ⬆ Envoyer » → « Envoyer ») : l'icône SVG le remplace.
    plain: function (text) { return String(text).replace(/^[\s\u2190-\u21FF\u2300-\u23FF\u25A0-\u27BF\u2B00-\u2BFF]+/, ""); },
    // Met une icône au début d'un élément (bouton, lien, ligne).
    prepend: function (node, icon) { node.insertBefore(icon, node.firstChild); return node; }
  };

  function framed() { try { return window.parent !== window; } catch (e) { return true; } }
  function notify(type) {
    if (framed() && paOrigin) { window.parent.postMessage({ type: type }, paOrigin); return true; }
    return false;
  }

  // Signes de vie pour la coque PythonAnywhere : elle n'affiche l'iframe qu'après « pa:ready » et revient à la
  // page de présentation si « pa:alive » s'arrête (tunnel coupé en cours de route).
  if (framed()) {
    notify("pa:ready");
    setInterval(function () { notify("pa:alive"); }, 20000);
  }

  // Changer de service (sidebar) : on REMPLACE la page courante au lieu d'en ajouter une,
  // sinon chaque clic s'empile dans l'historique du navigateur (bouton Retour).
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("a.nav-item");
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) { return; }
    e.preventDefault();
    location.replace(a.href);
  });

  // Avatar : si la photo ne charge pas (service arrêté, profil devenu privé), on la retire et l'initiale reste visible
  Array.prototype.forEach.call(document.querySelectorAll(".av img"), function (img) {
    function drop() { if (img.parentNode) { img.parentNode.removeChild(img); } }
    if (img.complete && img.naturalWidth === 0) { drop(); } else { img.addEventListener("error", drop); }
  });

  // Menu mobile
  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-toggle-sidebar]")) { body.classList.toggle("sidebar-open"); }
  });

  document.addEventListener("keydown", function (e) {           // Échap ferme le menu mobile
    if (e.key === "Escape" && body.classList.contains("sidebar-open")) { body.classList.remove("sidebar-open"); }
  });

  // Thème et langue : on envoie le formulaire dès qu'on change la valeur
  Array.prototype.forEach.call(document.querySelectorAll(".js-autosubmit"), function (el) {
    el.addEventListener("change", function () {
      // Envoi en arrière-plan puis rechargement : pas de nouvelle entrée d'historique (repli : envoi classique).
      var form = el.form;
      fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin",
                           headers: { "X-Requested-With": "fetch" } })
        .then(function (r) { if (!r.ok) { throw new Error("prefs"); } location.reload(); })
        .catch(function () { form.submit(); });
    });
  });

  // Déconnexion : on ferme la session ici, puis on demande à la coque de fermer celle de PythonAnywhere
  var logout = document.querySelector("form.js-logout");
  if (logout) {
    logout.addEventListener("submit", function (e) {
      e.preventDefault();
      fetch(logout.action, { method: "POST", credentials: "same-origin",
                             headers: { "X-CSRF-Token": logout.dataset.csrf, "X-Requested-With": "fetch" } })
        .catch(function () {})
        .then(function () { if (logout.dataset.home) { location.href = logout.dataset.home; }
          else if (!notify("pa:logout")) { location.href = paUrl; } });
    });
  }

  // Session expirée : on demande à la coque de recharger (nouveau code d'entrée). Garde-fou anti-boucle.
  if (body.dataset.expired) {
    var last = 0;
    try { last = parseInt(sessionStorage.getItem("expiredAt") || "0", 10); } catch (e) {}
    var now = Date.now();
    var sent = false;
    if (now - last > 15000) {
      try { sessionStorage.setItem("expiredAt", String(now)); } catch (e) {}
      sent = notify("pa:expired");
    }
    if (!sent) { var f = document.getElementById("standalone"); if (f) { f.hidden = false; } }
  }
})();
