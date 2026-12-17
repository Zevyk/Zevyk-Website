(function () {
  // Réglages d'animation de CET appareil (désactivé, forcé, test de fluidité…).
  // Le serveur maison change d'adresse (trycloudflare) à chaque redémarrage : son localStorage serait vidé à chaque
  // fois. Quand la page est dans la coque PythonAnywhere (adresse fixe), les réglages sont donc rangés LÀ-BAS : on les
  // demande par message au chargement, on lui envoie chaque changement. Hors coque, repli sur le localStorage.
  var body = document.body;
  var paOrigin = body.dataset.paOrigin || "";
  var KEYS = ["off", "force", "slow", "t", "notified", "fps"];

  function framed() { try { return window.parent !== window; } catch (e) { return true; } }
  var viaShell = framed() && !!paOrigin;
  var data = {}, loaded = false, waiting = [], timer = null;

  function lsGet(k) { try { return localStorage.getItem("fx." + k); } catch (e) { return null; } }
  function lsSet(k, v) { try { localStorage.setItem("fx." + k, v); } catch (e) {} }
  function lsDel(k) { try { localStorage.removeItem("fx." + k); } catch (e) {} }
  function post(msg) { try { window.parent.postMessage(msg, paOrigin); } catch (e) {} }

  function finish(d) {
    if (loaded) { return; }
    loaded = true;
    clearTimeout(timer);
    data = d || {};
    var list = waiting; waiting = [];
    list.forEach(function (cb) { cb(); });
  }
  function fromBrowser() {
    var d = {};
    KEYS.forEach(function (k) { var v = lsGet(k); if (v !== null) { d[k] = v; } });
    return d;
  }

  window.fxStore = {
    ready: function (cb) { if (loaded) { cb(); } else { waiting.push(cb); } },
    get: function (k) { return Object.prototype.hasOwnProperty.call(data, k) ? data[k] : null; },
    set: function (k, v) {
      v = String(v);
      data[k] = v;
      if (viaShell) { post({ type: "pa:fx-set", key: k, value: v }); } else { lsSet(k, v); }
    },
    del: function (k) {
      delete data[k];
      if (viaShell) { post({ type: "pa:fx-set", key: k, value: null }); } else { lsDel(k); }
    }
  };

  if (!viaShell) { finish(fromBrowser()); return; }

  window.addEventListener("message", function (e) {
    if (e.source !== window.parent || e.origin !== paOrigin) { return; }
    if (!e.data || e.data.type !== "pa:fx" || !e.data.data || typeof e.data.data !== "object") { return; }
    var d = {};
    KEYS.forEach(function (k) { var v = e.data.data[k]; if (typeof v === "string") { d[k] = v; } });
    finish(d);
  });
  // La coque ne répond pas (ancienne version restée en cache) : on se rabat sur le navigateur plutôt que d'attendre.
  timer = setTimeout(function () { viaShell = false; finish(fromBrowser()); }, 1500);
  post({ type: "pa:fx-get" });
})();
