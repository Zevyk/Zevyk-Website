GameHub.ready(function (game) {
  var EN = { you: "Your turn", them: "Opponent's turn", win: "You won!", lose: "You lost.", draw: "Draw.", wait: "Waiting for the board…" };
  var L = ({ fr: { you: "À toi de jouer", them: "Au tour de l'adversaire", win: "Tu as gagné !", lose: "Tu as perdu.", draw: "Égalité.", wait: "En attente du plateau…" }, en: EN })[game.lang] || EN;
  var box = document.createElement("div"), status = document.createElement("p"), grid = document.createElement("div"), cells = [];
  box.className = "ttt"; grid.className = "ttt-grid"; status.textContent = L.wait;
  for (var i = 0; i < 9; i++) {
    (function (i) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "ttt-cell"; b.setAttribute("aria-label", String(i + 1));
      b.addEventListener("click", function () { game.send("play", i); });
      cells.push(b); grid.appendChild(b);
    })(i);
  }
  box.appendChild(status); box.appendChild(grid); game.root.appendChild(box);
  game.on("state", function (s) {
    var mine = s.turn === game.me.id && !s.over;
    cells.forEach(function (b, i) { b.textContent = s.board[i]; b.disabled = !mine || !!s.board[i]; });
    status.textContent = s.over ? (s.winner === null ? L.draw : s.winner === game.me.id ? L.win : L.lose)
                                : (mine ? L.you : L.them) + " (" + s.marks[game.me.id] + ")";
  });
});
