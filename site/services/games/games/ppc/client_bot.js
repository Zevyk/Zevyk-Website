// Pierre-papier-ciseaux contre le bot : premier à deux manches. Le bot joue au hasard, sans tricher (il ne voit pas ton choix).
GameHub.ready(function (game) {
  var EN = { round: "Round", score: "You {a} – {b} Bot", choose: "Choose", win: "You won the round!", lose: "The bot won the round.", tie: "Round tied.", gwin: "You won the game!", glose: "The bot won the game.", replay: "Play again", bot: "Bot played" };
  var L = ({ fr: { round: "Manche", score: "Toi {a} – {b} Bot", choose: "Choisis", win: "Tu gagnes la manche !", lose: "Le bot gagne la manche.", tie: "Manche nulle.", gwin: "Tu as gagné la partie !", glose: "Le bot a gagné la partie.", replay: "Rejouer", bot: "Le bot a joué" }, en: EN })[game.lang] || EN;
  var ICON = { rock: "✊", paper: "✋", scissors: "✌️" }, BEATS = { rock: "scissors", paper: "rock", scissors: "paper" };
  var box = document.createElement("div"), info = document.createElement("p"), res = document.createElement("p"), pick = document.createElement("div"), replay = document.createElement("button");
  var me, bot, round, over, last;
  box.className = "ppc"; pick.className = "ppc-pick";
  replay.type = "button"; replay.className = "btn"; replay.textContent = L.replay; replay.hidden = true;
  var buttons = Object.keys(ICON).map(function (k) {
    var b = document.createElement("button"); b.type = "button"; b.textContent = ICON[k]; b.setAttribute("aria-label", k);
    b.addEventListener("click", function () { play(k); }); pick.appendChild(b); return b;
  });
  box.appendChild(info); box.appendChild(pick); box.appendChild(res); box.appendChild(replay); game.root.appendChild(box);

  function render() {
    info.textContent = L.round + " " + round + " · " + L.score.replace("{a}", me).replace("{b}", bot);
    buttons.forEach(function (x) { x.disabled = over; });
    replay.hidden = !over;
    if (over) { res.textContent = me > bot ? L.gwin : L.glose; }
    else if (last) { res.textContent = L.bot + " " + ICON[last.bot] + " — " + (last.win === 0 ? L.tie : last.win === 1 ? L.win : L.lose); }
    else { res.textContent = L.choose; }
  }
  function play(k) {
    if (over) { return; }
    var keys = Object.keys(ICON), b = keys[Math.floor(Math.random() * keys.length)];
    var win = BEATS[k] === b ? 1 : BEATS[b] === k ? -1 : 0;
    if (win === 1) { me++; } else if (win === -1) { bot++; }
    last = { bot: b, win: win };
    round++;
    over = me >= 2 || bot >= 2;
    render();
  }
  function newGame() { me = 0; bot = 0; round = 1; over = false; last = null; render(); }
  replay.addEventListener("click", newGame);
  newGame();
});
