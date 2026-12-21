GameHub.ready(function (game) {
  var L = game.s;
  var HANDS = ["rock", "paper", "scissors"], box = document.createElement("div"), info = document.createElement("p"), res = document.createElement("p"), pick = document.createElement("div");
  box.className = "ppc"; pick.className = "ppc-pick";
  function hand(k, cls) { var i = document.createElement("img"); i.src = game.file(k + ".svg"); i.alt = k; i.className = cls || "ppc-hand"; return i; }
  var buttons = HANDS.map(function (k) {
    var b = document.createElement("button"); b.type = "button"; b.appendChild(hand(k)); b.setAttribute("aria-label", k);
    b.addEventListener("click", function () { game.send("pick", k); }); pick.appendChild(b); return b;
  });
  box.appendChild(info); box.appendChild(pick); box.appendChild(res); game.root.appendChild(box);
  game.on("state", function (s) {
    var me = String(game.me.id), other = Object.keys(s.score).filter(function (k) { return k !== me; })[0], a = s.score[me], b = s.score[other];
    var done = s.picked.indexOf(game.me.id) >= 0;
    info.textContent = L.round + " " + s.round + " · " + L.score.replace("{a}", a).replace("{b}", b);
    buttons.forEach(function (x) { x.disabled = done || s.over; });
    res.textContent = s.over ? (a > b ? L.gwin : L.glose) : done ? L.wait : s.last ? (s.last.winner === null ? L.tie : s.last.winner === game.me.id ? L.win : L.lose) : L.choose;
  });
});
