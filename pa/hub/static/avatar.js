(function () {
  "use strict";
  // Photo de profil : recadrage dans le navigateur (zoom + déplacement), puis envoi d'une image carrée déjà réduite.
  // Le serveur la ré-encode de toute façon : ce script ne sert qu'à choisir la zone.
  var form = document.getElementById("pf-crop");
  var pick = document.getElementById("pf-pick"), file = document.getElementById("pf-file");
  var bio = document.getElementById("pf-bio"), count = document.getElementById("pf-count");
  if (bio && count) {
    bio.addEventListener("input", function () { count.textContent = bio.value.length + " / " + bio.maxLength; });
  }
  if (!form || !pick || !file) { return; }
  var canvas = document.getElementById("pf-stage"), zoom = document.getElementById("pf-zoom");
  var cancel = document.getElementById("pf-cancel"), msg = document.getElementById("pf-msg");
  var out = form.elements.avatar, ctx = canvas.getContext("2d");
  var S = canvas.width, BOX = 180, M = (S - BOX) / 2;          // zone visible = carré de 180 px au centre (le cercle y est inscrit)
  var img = null, base = 1, k = 1, ox = 0, oy = 0, drag = null;

  function clamp() {
    var w = img.width * base * k, h = img.height * base * k;
    ox = Math.min(M, Math.max(M + BOX - w, ox));
    oy = Math.min(M, Math.max(M + BOX - h, oy));
  }
  function draw() {
    ctx.fillStyle = "#0c0c2c"; ctx.fillRect(0, 0, S, S);
    if (img) { ctx.drawImage(img, ox, oy, img.width * base * k, img.height * base * k); }
  }
  function reset() { img = null; form.hidden = true; file.value = ""; msg.textContent = ""; zoom.value = "1"; }
  function load(f) {
    msg.textContent = "";
    if (!f || !/^image\//.test(f.type)) { form.hidden = false; msg.textContent = form.dataset.errType; return; }
    if (f.size > 12e6) { form.hidden = false; msg.textContent = form.dataset.errSize; return; }
    var r = new FileReader();
    r.onload = function () {
      var im = new Image();
      im.onload = function () {
        img = im; k = 1; zoom.value = "1";
        base = Math.max(BOX / im.width, BOX / im.height);
        ox = M + (BOX - im.width * base) / 2; oy = M + (BOX - im.height * base) / 2;
        form.hidden = false; clamp(); draw();
      };
      im.onerror = function () { form.hidden = false; msg.textContent = form.dataset.errType; };
      im.src = r.result;
    };
    r.readAsDataURL(f);
  }
  pick.addEventListener("click", function () { file.click(); });
  file.addEventListener("change", function () { load(file.files && file.files[0]); });
  cancel.addEventListener("click", function () { reset(); draw(); });

  zoom.addEventListener("input", function () {
    if (!img) { return; }
    var c = M + BOX / 2, cx = (c - ox) / (base * k), cy = (c - oy) / (base * k);   // on garde le centre de la zone
    k = parseFloat(zoom.value) || 1;
    ox = c - cx * base * k; oy = c - cy * base * k;
    clamp(); draw();
  });
  function scale() { return S / canvas.getBoundingClientRect().width; }
  canvas.addEventListener("pointerdown", function (e) {
    if (!img) { return; }
    drag = { x: e.clientX, y: e.clientY, ox: ox, oy: oy };
    try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* sans capture : le glissement marche quand même sur le canevas */ }
  });
  canvas.addEventListener("pointermove", function (e) {
    if (!drag) { return; }
    ox = drag.ox + (e.clientX - drag.x) * scale(); oy = drag.oy + (e.clientY - drag.y) * scale();
    clamp(); draw();
  });
  function end() { drag = null; }
  canvas.addEventListener("pointerup", end); canvas.addEventListener("pointercancel", end);
  canvas.addEventListener("keydown", function (e) {                    // au clavier : les flèches déplacent l'image
    var d = { ArrowLeft: [8, 0], ArrowRight: [-8, 0], ArrowUp: [0, 8], ArrowDown: [0, -8] }[e.key];
    if (!d || !img) { return; }
    e.preventDefault(); ox += d[0]; oy += d[1]; clamp(); draw();
  });

  form.addEventListener("submit", function (e) {
    if (!img) { e.preventDefault(); return; }
    var side = BOX / (base * k), o = document.createElement("canvas");
    o.width = o.height = 256;
    o.getContext("2d").drawImage(img, (M - ox) / (base * k), (M - oy) / (base * k), side, side, 0, 0, 256, 256);
    var data = o.toDataURL("image/webp", 0.9);
    if (data.indexOf("data:image/webp") !== 0) { data = o.toDataURL("image/jpeg", 0.9); }   // navigateurs sans encodage WebP
    out.value = data;
  });
})();
