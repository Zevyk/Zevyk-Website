// Copie ce dossier, renomme-le (a-z, 0-9, - et _), mets le même nom dans "id" de game.json, puis recharge les jeux dans Réglages.
GameHub.ready(function (game) {
  var p = document.createElement("p");
  p.textContent = "Salut " + game.me.pseudo + " !";
  game.root.appendChild(p);
  // game.submitScore(42).then(function (r) { console.log(r.best); });
});
