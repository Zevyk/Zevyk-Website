(function () {
  var body = document.body;
  if (!body.dataset.rescue) { return; }
  var btn = document.getElementById("rescue-restart");
  var msg = document.getElementById("rescue-msg");
  var strings = { restarting: body.dataset.tRestarting, failed: body.dataset.tFailed };

  function show(text) { if (msg) { msg.hidden = false; msg.textContent = text; } }
  function back() {
    fetch(location.href, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (r) { if (r.status !== 503) { location.reload(); } })
      .catch(function () {});
  }
  setInterval(back, 4000);

  if (btn) {
    btn.addEventListener("click", function () {
      btn.disabled = true;
      show(strings.restarting);
      fetch("/_pa/rescue/restart", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": body.dataset.csrf },
        body: JSON.stringify({ sid: body.dataset.sid, service: body.dataset.service })
      }).then(function (r) {
        if (r.ok) { setTimeout(back, 800); } else { btn.disabled = false; show(strings.failed); }
      }).catch(function () { btn.disabled = false; show(strings.failed); });
    });
  }
})();
