GameHub.ready(function (game) {
  var EN = { round: "Round", score: "You {a} – {b} Opponent", choose: "Choose", wait: "Waiting for the opponent…", win: "You won the round!", lose: "You lost the round.", tie: "Round tied.", gwin: "You won the game!", glose: "You lost the game." };
  var L = ({ fr: { round: "Manche", score: "Toi {a} – {b} Adversaire", choose: "Choisis", wait: "En attente de l'adversaire…", win: "Tu gagnes la manche !", lose: "Tu perds la manche.", tie: "Manche nulle.", gwin: "Tu as gagné la partie !", glose: "Tu as perdu la partie." }, en: EN })[game.lang] || EN;
  var ICON = { rock: "✊", paper: "✋", scissors: "✌️" }, box = document.createElement("div"), info = document.createElement("p"), res = document.createElement("p"), pick = document.createElement("div");
  box.className = "ppc"; pick.className = "ppc-pick";
  var buttons = Object.keys(ICON).map(function (k) {
    var b = document.createElement("button"); b.type = "button"; b.textContent = ICON[k]; b.setAttribute("aria-label", k);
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
