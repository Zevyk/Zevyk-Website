// Pierre-papier-ciseaux local : deux joueurs sur le même écran. Chacun choisit à son tour, l'écran est masqué entre les deux
// choix (« passe l'appareil »), puis le résultat est révélé. Premier à deux manches.
GameHub.ready(function (game) {
  var L = game.s;
  var HANDS = ["rock", "paper", "scissors"], BEATS = { rock: "scissors", paper: "rock", scissors: "paper" };
  var box = document.createElement("div"), info = document.createElement("p"), res = document.createElement("p"), pick = document.createElement("div"), action = document.createElement("button");
  var score, round, picks, phase;               // phase : "p1" | "pass" | "p2" | "result" | "over"
  box.className = "ppc"; pick.className = "ppc-pick";
  action.type = "button"; action.className = "btn";
  function hand(k, cls) { var i = document.createElement("img"); i.src = game.file(k + ".svg"); i.alt = k; i.className = cls || "ppc-hand"; return i; }
  var buttons = HANDS.map(function (k) {
    var b = document.createElement("button"); b.type = "button"; b.appendChild(hand(k)); b.setAttribute("aria-label", k);
    b.addEventListener("click", function () { choose(k); }); pick.appendChild(b); return b;
  });
  box.appendChild(info); box.appendChild(pick); box.appendChild(res); box.appendChild(action); game.root.appendChild(box);

  function render() {
    info.textContent = L.round + " " + round + " · " + L.score.replace("{a}", score[0]).replace("{b}", score[1]);
    pick.hidden = !(phase === "p1" || phase === "p2");
    action.hidden = !(phase === "pass" || phase === "result" || phase === "over");
    if (phase === "p1") { res.textContent = L.pick.replace("{p}", 1); }
    else if (phase === "p2") { res.textContent = L.pick.replace("{p}", 2); }
    else if (phase === "pass") { res.textContent = L.pass.replace("{p}", 2).replace("{o}", 1); action.textContent = L.ready; }
    else {
      var a = picks[0], b = picks[1], w = BEATS[a] === b ? 1 : BEATS[b] === a ? 2 : 0;
      res.textContent = "";                                       // « {x} » et « {y} » du texte deviennent les deux mains
      L.reveal.split(/(\{[xy]\})/).forEach(function (part) { res.appendChild(part === "{x}" ? hand(a) : part === "{y}" ? hand(b) : document.createTextNode(part)); });
      res.appendChild(document.createTextNode(" " + (w ? L.win.replace("{p}", w) : L.tie)));
      if (phase === "over") { res.appendChild(document.createTextNode(" " + L.gwin.replace("{p}", score[0] > score[1] ? 1 : 2))); action.textContent = L.replay; }
      else { action.textContent = L.next; }
    }
  }
  function choose(k) {
    if (phase === "p1") { picks = [k]; phase = "pass"; }
    else if (phase === "p2") {
      picks.push(k);
      var a = picks[0], b = picks[1];
      if (BEATS[a] === b) { score[0]++; } else if (BEATS[b] === a) { score[1]++; }
      phase = Math.max(score[0], score[1]) >= 2 ? "over" : "result";
    }
    render();
  }
  action.addEventListener("click", function () {
    if (phase === "pass") { phase = "p2"; }
    else if (phase === "result") { round++; picks = []; phase = "p1"; }
    else if (phase === "over") { newGame(); return; }
    render();
  });
  function newGame() { score = [0, 0]; round = 1; picks = []; phase = "p1"; render(); }
  newGame();
});
