GameHub.ready(function (game) {
  var EN = { you: "Your turn", ai: "The AI is thinking…", win: "You won!", lose: "The AI won.", draw: "Draw.", replay: "Play again",
             level: "Level", easy: "Easy", hard: "Hard (unbeatable)", tally: "Wins {w} · Draws {d} · Losses {l}" };
  var L = ({ fr: { you: "À toi de jouer", ai: "L'IA réfléchit…", win: "Tu as gagné !", lose: "L'IA a gagné.", draw: "Égalité.", replay: "Rejouer",
                   level: "Niveau", easy: "Facile", hard: "Difficile (imbattable)", tally: "Victoires {w} · Nuls {d} · Défaites {l}" }, en: EN })[game.lang] || EN;

  // ── L'IA ──────────────────────────────────────────────────────────────
  // Pour mettre la tienne : remplace aiMove(). Elle reçoit le plateau (9 cases : "", "X" ou "O"), la marque à jouer
  // et le niveau ("easy" | "hard"), et rend l'index (0 à 8) de la case choisie.
  var LINES = [[0, 1, 2], [3, 4, 5], [6, 7, 8], [0, 3, 6], [1, 4, 7], [2, 5, 8], [0, 4, 8], [2, 4, 6]];
  function winner(b) {
    for (var i = 0; i < LINES.length; i++) {
      var l = LINES[i];
      if (b[l[0]] && b[l[0]] === b[l[1]] && b[l[0]] === b[l[2]]) { return b[l[0]]; }
    }
    return b.every(Boolean) ? "draw" : null;
  }
  function minimax(b, turn, me) {
    var w = winner(b);
    if (w) { return w === me ? 1 : w === "draw" ? 0 : -1; }
    var best = turn === me ? -2 : 2;
    for (var i = 0; i < 9; i++) {
      if (!b[i]) {
        b[i] = turn;
        var s = minimax(b, turn === "X" ? "O" : "X", me);
        b[i] = "";
        best = turn === me ? Math.max(best, s) : Math.min(best, s);
      }
    }
    return best;
  }
  function aiMove(b, me, level) {
    var free = [], other = me === "X" ? "O" : "X";
    for (var i = 0; i < 9; i++) { if (!b[i]) { free.push(i); } }
    if (level === "easy" && Math.random() < 0.7) { return free[Math.floor(Math.random() * free.length)]; }
    var bestScore = -2, moves = [];
    free.forEach(function (i) {
      b[i] = me;
      var s = minimax(b, other, me);
      b[i] = "";
      if (s > bestScore) { bestScore = s; moves = [i]; } else if (s === bestScore) { moves.push(i); }
    });
    return moves[Math.floor(Math.random() * moves.length)];
  }

  // ── Interface ─────────────────────────────────────────────────────────
  var board, over, turn, mine, ai, startsFirst = false, level = "hard", timer = null, tally = { w: 0, d: 0, l: 0 }, cells = [];
  var box = document.createElement("div"), status = document.createElement("p"), grid = document.createElement("div");
  var row = document.createElement("div"), label = document.createElement("label"), select = document.createElement("select");
  var replay = document.createElement("button"), tallyEl = document.createElement("p");
  box.className = "ttt"; grid.className = "ttt-grid"; tallyEl.className = "muted"; row.className = "ttt-row";
  select.id = "level"; label.htmlFor = "level"; label.textContent = L.level + " ";
  [["easy", L.easy], ["hard", L.hard]].forEach(function (o) {
    var opt = document.createElement("option"); opt.value = o[0]; opt.textContent = o[1]; select.appendChild(opt);
  });
  select.value = level;
  replay.type = "button"; replay.className = "btn"; replay.textContent = L.replay;
  for (var i = 0; i < 9; i++) {
    (function (i) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "ttt-cell"; b.setAttribute("aria-label", String(i + 1));
      b.addEventListener("click", function () { play(i); });
      cells.push(b); grid.appendChild(b);
    })(i);
  }
  row.appendChild(label); row.appendChild(select); row.appendChild(replay);
  box.appendChild(status); box.appendChild(grid); box.appendChild(tallyEl); box.appendChild(row); game.root.appendChild(box);

  function finished() {
    var w = winner(board);
    if (!w) { return false; }
    over = true;
    if (w === "draw") { tally.d++; } else if (w === mine) { tally.w++; } else { tally.l++; }
    return true;
  }
  function render() {
    cells.forEach(function (b, i) { b.textContent = board[i]; b.disabled = over || turn !== mine || !!board[i]; });
    var w = winner(board);
    status.textContent = over ? (w === "draw" ? L.draw : w === mine ? L.win : L.lose) : turn === mine ? L.you + " (" + mine + ")" : L.ai;
    tallyEl.textContent = L.tally.replace("{w}", tally.w).replace("{d}", tally.d).replace("{l}", tally.l);
  }
  function think() {
    timer = setTimeout(function () {
      board[aiMove(board.slice(), ai, level)] = ai;
      if (!finished()) { turn = mine; }
      render();
    }, 350);
  }
  function play(i) {
    if (over || turn !== mine || board[i]) { return; }
    board[i] = mine;
    if (!finished()) { turn = ai; think(); }
    render();
  }
  function newGame() {                      // celui qui commence change à chaque partie (il joue X)
    clearTimeout(timer);
    startsFirst = !startsFirst;
    board = ["", "", "", "", "", "", "", "", ""]; over = false;
    mine = startsFirst ? "X" : "O"; ai = startsFirst ? "O" : "X"; turn = "X";
    render();
    if (turn === ai) { think(); }
  }
  replay.addEventListener("click", newGame);
  select.addEventListener("change", function () { level = select.value; startsFirst = !startsFirst; newGame(); });
  newGame();
});
