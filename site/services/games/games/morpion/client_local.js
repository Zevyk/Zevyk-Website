// Morpion local : deux joueurs sur le même écran, tout se passe dans le navigateur (pas de serveur).
GameHub.ready(function (game) {
  var EN = { turn: "Player {p}'s turn ({m})", win: "Player {p} wins!", draw: "Draw.", replay: "Play again", tally: "Player 1: {a} · Draws: {d} · Player 2: {b}" };
  var L = ({ fr: { turn: "Au tour du joueur {p} ({m})", win: "Le joueur {p} gagne !", draw: "Égalité.", replay: "Rejouer", tally: "Joueur 1 : {a} · Nuls : {d} · Joueur 2 : {b}" }, en: EN })[game.lang] || EN;
  var LINES = [[0, 1, 2], [3, 4, 5], [6, 7, 8], [0, 3, 6], [1, 4, 7], [2, 5, 8], [0, 4, 8], [2, 4, 6]];
  var board, over, turn, first = 1, tally = { a: 0, d: 0, b: 0 }, cells = [];     // joueur 1 = X au premier tour, puis on alterne
  var box = document.createElement("div"), status = document.createElement("p"), grid = document.createElement("div");
  var tallyEl = document.createElement("p"), replay = document.createElement("button");
  box.className = "ttt"; grid.className = "ttt-grid"; tallyEl.className = "muted";
  replay.type = "button"; replay.className = "btn"; replay.textContent = L.replay;
  for (var i = 0; i < 9; i++) {
    (function (i) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "ttt-cell"; b.setAttribute("aria-label", String(i + 1));
      b.addEventListener("click", function () { play(i); });
      cells.push(b); grid.appendChild(b);
    })(i);
  }
  box.appendChild(status); box.appendChild(grid); box.appendChild(tallyEl); box.appendChild(replay); game.root.appendChild(box);

  // joueur (1 ou 2) qui a la marque X dans cette partie : celui qui commence
  function markOf(p) { return p === first ? "X" : "O"; }
  function playerOf(mark) { return mark === "X" ? first : 3 - first; }
  function winner() {
    for (var k = 0; k < LINES.length; k++) {
      var l = LINES[k];
      if (board[l[0]] && board[l[0]] === board[l[1]] && board[l[0]] === board[l[2]]) { return board[l[0]]; }
    }
    return board.every(Boolean) ? "draw" : null;
  }
  function render() {
    var w = winner();
    cells.forEach(function (b, i) { b.textContent = board[i]; b.disabled = over || !!board[i]; });
    status.textContent = over ? (w === "draw" ? L.draw : L.win.replace("{p}", playerOf(w)))
                              : L.turn.replace("{p}", turn).replace("{m}", markOf(turn));
    tallyEl.textContent = L.tally.replace("{a}", tally.a).replace("{d}", tally.d).replace("{b}", tally.b);
  }
  function play(i) {
    if (over || board[i]) { return; }
    board[i] = markOf(turn);
    var w = winner();
    if (w) {
      over = true;
      if (w === "draw") { tally.d++; } else if (playerOf(w) === 1) { tally.a++; } else { tally.b++; }
    } else { turn = 3 - turn; }
    render();
  }
  function newGame() {
    first = 3 - first;                    // l'autre joueur commence (et prend les X) à chaque nouvelle partie
    board = ["", "", "", "", "", "", "", "", ""]; over = false; turn = first;
    render();
  }
  replay.addEventListener("click", newGame);
  first = 2; newGame();                   // le joueur 1 ouvre la première partie
});
