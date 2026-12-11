(function () {
  "use strict";
  var root = document.getElementById("yt") || document.getElementById("yta");
  if (!root) { return; }
  var S = JSON.parse(root.dataset.strings), CSRF = root.dataset.csrf;
  var $ = function (id) { return document.getElementById(id); };

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) { e.className = cls; } if (text != null) { e.textContent = text; } return e; }
  function fmt(tpl, v) { return String(tpl).replace(/\{(\w+)\}/g, function (m, k) { return v[k] != null ? v[k] : m; }); }
  function api(path, body) {
    var init = { credentials: "same-origin", cache: "no-store", headers: { "X-Requested-With": "fetch", "X-CSRF-Token": CSRF } };
    if (body !== undefined) { init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
    return fetch(path, init).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (d) {
        if (r.status === 401) { location.reload(); throw new Error("session"); }
        if (!r.ok) { var e = new Error((d && d.error) || "generic"); e.detail = d; throw e; }
        return d;
      });
    });
  }
  function errText(e) { return (e && S.err[e.message]) || S.err.generic; }

  // ── Page de téléchargement ──────────────────────────────────────────
  if (root.id === "yt") {
    var cfg = JSON.parse(root.dataset.cfg), format = "mp4", timer = 0;
    var jobsEl = $("yt-jobs"), msg = $("yt-msg"), go = $("yt-go");

    var setFormat = function (f) {
      format = f;
      Array.prototype.forEach.call(root.querySelectorAll("[data-fmt]"), function (b) {
        var on = b.dataset.fmt === f; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on);
      });
      $("yt-qlbl").textContent = f === "mp4" ? S.q_video : S.q_audio;
      var sel = $("yt-q"); while (sel.firstChild) { sel.removeChild(sel.firstChild); }
      cfg.formats[f].forEach(function (q) {
        var o = el("option", null, f === "mp3" ? fmt(S.kbps, { q: q }) : q); o.value = q;
        if (q === cfg["default"][f]) { o.selected = true; } sel.appendChild(o);
      });
    };
    var qlabel = function (j) { return j.format === "mp3" ? fmt(S.kbps, { q: j.quality }) : j.quality; };

    var card = function (j, now) {
      var c = el("article", "yt-card yt-job"), top = el("div", "yt-between");
      top.appendChild(el("strong", null, j.title || S.starting));
      top.appendChild(el("span", "muted yt-mono yt-small", j.format.toUpperCase() + " · " + qlabel(j)));
      c.appendChild(top);
      if (j.status === "queued" || j.status === "running") {
        var bar = el("div", "yt-bar"), fill = el("div"); fill.style.width = (j.progress || 0) + "%"; bar.appendChild(fill); c.appendChild(bar);
        var line = el("div", "yt-between"), parts = [];
        parts.push(j.status === "queued" ? S.queued : Math.round(j.progress || 0) + " %");
        if (j.speed) { parts.push((j.speed / 1e6).toFixed(1) + " MB/s"); }
        if (j.eta != null) { parts.push(fmt(S.eta, { s: j.eta })); }
        line.appendChild(el("span", "muted yt-mono yt-small", parts.join(" · ")));
        var stop = el("button", "btn ghost small", S.cancel); stop.type = "button";
        stop.addEventListener("click", function () { stop.disabled = true; api("api/jobs/" + j.id + "/cancel", {}).catch(function () {}).then(refresh); });
        line.appendChild(stop); c.appendChild(line);
      } else if (j.status === "done") {
        var l2 = el("div", "yt-between"), mins = Math.max(0, Math.ceil((j.expires - now) / 60));
        l2.appendChild(el("span", "muted yt-mono yt-small", fmt(S.avail, { size: (j.size / 1e6).toFixed(1) + " MB", min: mins })));
        var a = el("a", "btn small", S.get_file); a.href = "api/jobs/" + j.id + "/file"; l2.appendChild(a); c.appendChild(l2);
      } else if (j.status === "error") {
        c.appendChild(el("div", "yt-err yt-small", fmt(S.failed, { reason: S.reason[j.reason] || S.reason.unknown })));
      } else {
        c.appendChild(el("div", "muted yt-small", j.status === "cancelled" ? S.cancelled : S.expired));
      }
      return c;
    };

    var render = function (s) {
      var q = s.quota;
      $("yt-qtext").textContent = q.used + " / " + q.limit;
      $("yt-qbar").style.width = (q.limit ? Math.min(100, q.used / q.limit * 100) : 0) + "%";
      go.disabled = q.remaining <= 0;
      while (jobsEl.firstChild) { jobsEl.removeChild(jobsEl.firstChild); }
      s.jobs.forEach(function (j) { jobsEl.appendChild(card(j, s.now)); });
      return s.jobs.some(function (j) { return j.status === "queued" || j.status === "running"; });
    };

    var refresh = function () {
      clearTimeout(timer);
      return api("api/state").then(render, function () { return false; }).then(function (busy) {
        if (!document.hidden) { timer = setTimeout(refresh, busy ? 1000 : 5000); }   // en direct tant que l'onglet est visible
      });
    };
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { refresh(); } });

    Array.prototype.forEach.call(root.querySelectorAll("[data-fmt]"), function (b) { b.addEventListener("click", function () { setFormat(b.dataset.fmt); }); });
    $("yt-form").addEventListener("submit", function (e) {
      e.preventDefault(); msg.hidden = true; go.disabled = true;
      api("api/jobs", {
        url: $("yt-url").value, format: format, quality: $("yt-q").value, cover: $("yt-m-cover").checked,
        meta: { title: $("yt-m-title").value, artist: $("yt-m-artist").value, album: $("yt-m-album").value, year: $("yt-m-year").value, genre: $("yt-m-genre").value }
      }).then(function () { $("yt-url").value = ""; }, function (err) {
        if (err.message !== "session") { msg.textContent = errText(err); msg.hidden = false; }
      }).then(refresh);
    });
    setFormat("mp4"); refresh();
  }

  // ── Page d'administration ───────────────────────────────────────────
  if (root.id === "yta") {
    var say = function (id, text, ok) { var p = $(id); p.textContent = text; p.className = "yt-note " + (ok ? "yt-ok" : "yt-err"); };
    api("api/admin/info").then(function (d) { $("yta-ver").textContent = d.ytdlp || S.not_installed; }, function () { $("yta-ver").textContent = "?"; });
    $("yta-limits").addEventListener("submit", function (e) {
      e.preventDefault();
      var body = {}; ["user", "vip", "moderator", "admin"].forEach(function (r) { body[r] = $("yta-" + r).value; });
      api("api/admin/limits", body).then(function () { say("yta-lmsg", S.saved, true); }, function (err) { say("yta-lmsg", errText(err), false); });
    });
    $("yta-upd").addEventListener("click", function () {
      var b = $("yta-upd"); b.disabled = true; say("yta-umsg", S.updating, true);
      api("api/admin/update-ytdlp", {}).then(function (d) { $("yta-ver").textContent = d.version || "?"; say("yta-umsg", S.updated, true); },
        function (err) { say("yta-umsg", errText(err) + (err.detail && err.detail.detail ? " — " + err.detail.detail : ""), false); }).then(function () { b.disabled = false; });
    });
  }
})();
