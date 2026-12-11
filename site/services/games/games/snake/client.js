GameHub.ready(function (game) {
  var L = { fr: { score: "Score", best: "Record", over: "Perdu ! Entrée ou toucher pour rejouer.", hint: "Flèches, ZQSD/WASD ou glisser." },
            en: { score: "Score", best: "Best", over: "Game over! Press Enter or tap to replay.", hint: "Arrows, WASD or swipe." } }[game.lang] || {};
  L = L.score ? L : { score: "Score", best: "Best", over: "Game over! Press Enter or tap to replay.", hint: "Arrows, WASD or swipe." };
  var N = 20, PX = 22, box = document.createElement("div"), info = document.createElement("div"), hint = document.createElement("div");
  var canvas = document.createElement("canvas"), ctx = canvas.getContext("2d"), css = getComputedStyle(document.body);
  function color(name, fallback) { return css.getPropertyValue(name).trim() || fallback; }
  var C = { bg: color("--bg-card", "#111"), snake: color("--primary", "#4f6ef7"), food: color("--danger", "#ef4444") };
  box.className = "snake-box"; canvas.width = canvas.height = N * PX; hint.className = "muted"; hint.textContent = L.hint;
  box.appendChild(info); box.appendChild(canvas); box.appendChild(hint); game.root.appendChild(box);

  var snake, dir, queue, food, score, best = 0, timer = null, alive = false;
  function place() {
    do { food = { x: Math.floor(Math.random() * N), y: Math.floor(Math.random() * N) }; }
    while (snake.some(function (s) { return s.x === food.x && s.y === food.y; }));
  }
  function show(msg) { info.textContent = L.score + " " + score + " · " + L.best + " " + best + (msg ? " — " + msg : ""); }
  function draw() {
    ctx.fillStyle = C.bg; ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = C.food; ctx.fillRect(food.x * PX + 2, food.y * PX + 2, PX - 4, PX - 4);
    ctx.fillStyle = C.snake;
    snake.forEach(function (s) { ctx.fillRect(s.x * PX + 1, s.y * PX + 1, PX - 2, PX - 2); });
  }
  function start() {
    snake = [{ x: 10, y: 10 }, { x: 9, y: 10 }, { x: 8, y: 10 }]; dir = { x: 1, y: 0 }; queue = []; score = 0; alive = true;
    place(); show(); draw(); clearInterval(timer); timer = setInterval(step, 110);
  }
  function over() {
    alive = false; clearInterval(timer); show(L.over);
    game.submitScore(score).then(function (r) { if (r && r.best !== undefined) { best = r.best; show(L.over); } });
  }
  function step() {
    if (queue.length) { dir = queue.shift(); }
    var head = { x: snake[0].x + dir.x, y: snake[0].y + dir.y };
    if (head.x < 0 || head.y < 0 || head.x >= N || head.y >= N || snake.some(function (s) { return s.x === head.x && s.y === head.y; })) { return over(); }
    snake.unshift(head);
    if (head.x === food.x && head.y === food.y) { score += 1; place(); } else { snake.pop(); }
    show(); draw();
  }
  function turn(x, y) {
    var last = queue.length ? queue[queue.length - 1] : dir;
    if (last.x + x !== 0 || last.y + y !== 0) { if (queue.length < 3) { queue.push({ x: x, y: y }); } }
  }
  var KEYS = { ArrowUp: [0, -1], w: [0, -1], z: [0, -1], ArrowDown: [0, 1], s: [0, 1], ArrowLeft: [-1, 0], a: [-1, 0], q: [-1, 0], ArrowRight: [1, 0], d: [1, 0] };
  document.addEventListener("keydown", function (e) {
    var k = KEYS[e.key] || KEYS[(e.key || "").toLowerCase()];
    if (k) { e.preventDefault(); if (alive) { turn(k[0], k[1]); } } else if (e.key === "Enter" && !alive) { start(); }
  });
  var t0 = null;
  canvas.addEventListener("touchstart", function (e) { t0 = e.touches[0]; if (!alive) { start(); } }, { passive: true });
  canvas.addEventListener("touchend", function (e) {
    if (!t0 || !alive) { return; }
    var dx = e.changedTouches[0].clientX - t0.clientX, dy = e.changedTouches[0].clientY - t0.clientY;
    if (Math.abs(dx) > Math.abs(dy)) { turn(dx > 0 ? 1 : -1, 0); } else { turn(0, dy > 0 ? 1 : -1); }
  }, { passive: true });
  start();
});
