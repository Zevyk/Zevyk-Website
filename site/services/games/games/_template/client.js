// Copie ce dossier, renomme-le (a-z, 0-9, - et _), mets le même nom dans "id" de game.json, puis recharge les jeux dans Réglages.
GameHub.ready(function (game) {
  var p = document.createElement("p");
  // Pas de texte en dur : ajoute-le dans lang/en/games.json (s.<id>.client.hello) et lis-le avec game.s.hello.
  p.textContent = (game.s.hello || "Hello {name}!").replace("{name}", game.me.pseudo);
  game.root.appendChild(p);
  // game.submitScore(42).then(function (r) { console.log(r.best); });
});
