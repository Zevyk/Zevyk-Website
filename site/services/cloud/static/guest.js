(function () {
  "use strict";
  // Page invité : entrer un code de partage et recevoir le fichier, rien d'autre.
  var root = document.getElementById("cl-guest-share");
  if (!root) { return; }
  var S;
  try { S = JSON.parse(root.dataset.strings); } catch (e) { S = null; }
  if (!S || !S.err) {                                   // sécurité : le bouton reste utilisable même si les textes manquent
    S = { units: "B,KB,MB,GB,TB", password: "Password", unlock: "Download", folder: "Folder", shared_info: "{name} · {size}",
          err: { generic: "Error", not_found: "Not found", forbidden: "Not allowed", bad_password: "Wrong password", too_many_tries: "Too many attempts" } };
  }
  var CSRF = root.dataset.csrf, U = S.units.split(","), out = document.getElementById("g-result");

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function fmt(tpl, v) { return tpl.replace(/\{(\w+)\}/g, function (m, k) { return v[k] != null ? v[k] : m; }); }
  function bytes(n) { var i = 0; while (n >= 1024 && i < U.length - 1) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + U[i]; }
  function clear() { out.className = ""; while (out.firstChild) { out.removeChild(out.firstChild); } }
  function error(e) {
    if (e.message === "session") { return; }
    var p = el("p", "cl-msg err", (S.err && S.err[e.message]) || S.err.generic);
    out.appendChild(p);
  }
  function api(path, body) {
    var init = { credentials: "same-origin", cache: "no-store", headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF } };
    if (body !== undefined) { init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    return fetch(path, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (d) {
        if (r.status === 401) { location.reload(); throw new Error("session"); }
        if (!r.ok) { throw new Error((d && d.error) || "generic"); }
        return d;
      });
    });
  }
  function receive(base, password) {
    return api(base + "/unlock", { password: password }).then(function (t) {
      var a = document.createElement("a");
      a.href = base + "/download?ticket=" + encodeURIComponent(t.ticket); a.download = "";
      document.body.appendChild(a); a.click(); a.remove();
    });
  }

  function open() {
    var code = document.getElementById("g-code").value.trim(), base = "api/shared/" + encodeURIComponent(code);
    clear();
    if (!code) { return; }
    api(base).then(function (d) {
      out.className = "cl-card-in";
      out.appendChild(Zevyk.prepend(el("div", null, fmt(S.shared_info, { name: d.name, size: d.dir ? S.folder : bytes(d.size) })), Zevyk.asset("cloud", "icons/" + (d.dir ? "folder" : "file") + ".svg")));
      var pw = el("input", "cl-inp"); pw.type = "password"; pw.placeholder = S.password; pw.autocomplete = "off"; pw.hidden = !d.locked;
      var b = el("button", "btn small", S.unlock); b.type = "button";
      function go() { receive(base, pw.value).catch(function (e) { error(e); }); }
      b.addEventListener("click", go);
      pw.addEventListener("keydown", function (e) { if (e.key === "Enter") { go(); } });
      out.appendChild(pw); out.appendChild(b);
      if (d.locked) { pw.focus(); } else { go(); }     // sans mot de passe : le fichier arrive tout de suite
    }).catch(error);
  }
  document.getElementById("g-open").addEventListener("click", open);
  document.getElementById("g-code").addEventListener("keydown", function (e) { if (e.key === "Enter") { open(); } });
})();
