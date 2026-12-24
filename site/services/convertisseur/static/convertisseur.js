(function () {
  "use strict";
  var root = document.getElementById("cv");
  if (!root) { return; }
  var C = JSON.parse(root.dataset.config), S = C.s, CSRF = root.dataset.csrf;
  function $(id) { return document.getElementById("cv-" + id); }
  function el(tag, text, cls) { var e = document.createElement(tag); if (text != null) { e.textContent = text; } if (cls) { e.className = cls; } return e; }
  function fmt(t, v) { return String(t).replace(/\{(\w+)\}/g, function (m, k) { return v[k] != null ? v[k] : m; }); }
  function say(text, bad) { $("msg").textContent = text || ""; $("msg").className = bad ? "err" : ""; }
  function fail(code) { say(S["e_" + code] || S.e_generic, true); }
  var file = null, timer = 0, sending = false;

  var drop = $("drop");
  drop.querySelector("strong").textContent = S.choose;
  drop.querySelector("span").textContent = S.hint;
  root.querySelector("h2").textContent = S.mine;
  var labels = root.querySelectorAll(".cv-form label span");
  labels[0].textContent = S.to; labels[1].textContent = S.quality;
  ["medium", "high", "light"].forEach(function (q) { var o = el("option", S["q_" + q]); o.value = q; $("quality").appendChild(o); });
  $("go").textContent = S.convert;

  function pick(f) {
    if (!f) { return; }
    var ext = f.name.split(".").pop().toLowerCase(), family = C.in[ext];
    file = null; $("form").hidden = true; say("");
    if (!family) { fail("bad_type"); return; }
    if (f.size > C.max) { fail("too_big"); return; }
    if (family === "document" && !C.office) { fail("no_office"); return; }
    file = f;
    $("name").textContent = f.name + " (" + (f.size / 1048576).toFixed(1) + " " + S.mb + ")";
    var list = $("target"); list.textContent = "";
    C.out[family].forEach(function (t) { if (t !== ext) { var o = el("option", t.toUpperCase()); o.value = t; list.appendChild(o); } });
    $("form").hidden = false;
  }
  $("file").onchange = function () { pick(this.files[0]); this.value = ""; };
  ["dragenter", "dragover", "dragleave", "drop"].forEach(function (name) {
    drop.addEventListener(name, function (ev) {
      ev.preventDefault();
      drop.classList.toggle("over", name === "dragenter" || name === "dragover");
      if (name === "drop") { pick(ev.dataTransfer.files[0]); }
    });
  });

  $("form").onsubmit = function (ev) {
    ev.preventDefault();
    if (!file || sending) { return; }
    var data = new FormData();
    data.append("target", $("target").value); data.append("quality", $("quality").value); data.append("file", file);
    var x = new XMLHttpRequest();                       // XMLHttpRequest pour suivre l'envoi
    sending = true; $("go").disabled = true;
    function done() { sending = false; $("go").disabled = false; }
    x.upload.onprogress = function (e) { if (e.lengthComputable) { say(fmt(S.sending, { n: Math.round(e.loaded * 100 / e.total) })); } };
    x.onload = function () {
      done();
      var d = {}; try { d = JSON.parse(x.responseText); } catch (e) { /* page d'erreur */ }
      if (x.status === 200) { say(""); file = null; $("form").hidden = true; poll(); } else { fail(x.status === 413 ? "too_big" : d.error); }
    };
    x.onerror = function () { done(); fail("generic"); };
    x.open("POST", "api/convert");
    x.setRequestHeader("X-CSRF-Token", CSRF); x.setRequestHeader("X-Requested-With", "fetch");
    x.send(data);
  };

  function cancel(id) {
    fetch("api/cancel/" + id, { method: "POST", headers: { "X-CSRF-Token": CSRF, "X-Requested-With": "fetch" } }).then(poll);
  }
  function draw(d) {
    $("quota").textContent = fmt(S.quota, { used: d.used, limit: d.limit });
    var box = $("jobs"); box.textContent = "";
    if (!d.jobs.length) { box.appendChild(el("li", S.empty, "muted")); }
    d.jobs.forEach(function (j) {
      var li = el("li"), info = el("div", j.name);
      var text = j.status === "done" ? fmt(S.st_done, { n: j.minutes }) : j.status === "running" ? fmt(S.st_running, { n: j.pct }) : S["st_" + j.status];
      info.appendChild(el("small", text)); li.appendChild(info);
      if (j.status === "done") { var a = el("a", S.download, "btn"); a.href = "download/" + j.id; a.setAttribute("download", ""); li.appendChild(a); }
      var b = el("button", j.status === "queued" || j.status === "running" ? S.cancel : S.remove, "btn ghost");
      b.type = "button"; b.onclick = function () { cancel(j.id); }; li.appendChild(b);
      box.appendChild(li);
    });
  }
  function poll() {
    clearTimeout(timer);
    fetch("api/state", { cache: "no-store", headers: { "X-Requested-With": "fetch" } }).then(function (r) {
      if (r.status === 401) { location.reload(); }
      if (!r.ok) { throw new Error(); }
      return r.json();
    }).then(function (d) {
      draw(d);
      var active = d.jobs.some(function (j) { return j.status === "queued" || j.status === "running"; });
      timer = setTimeout(poll, active ? 2000 : 20000);
    }).catch(function () { timer = setTimeout(poll, 5000); });
  }
  poll();
})();
