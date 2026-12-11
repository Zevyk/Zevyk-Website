# coding: utf-8
"""Pierre-papier-ciseaux : les choix restent secrets côté serveur jusqu'à ce que les deux joueurs aient joué."""
BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}


class Game:
    def __init__(self, ctx):
        self.ctx = ctx
        self.ids = [p["id"] for p in ctx.players[:2]]
        self.score, self.pick, self.round, self.over = {i: 0 for i in self.ids}, {}, 1, False

    def _state(self, last=None):
        return {"score": self.score, "picked": list(self.pick), "round": self.round, "last": last, "over": self.over}

    def on_connect(self, pid):
        self.ctx.send(pid, "state", self._state())

    def on_message(self, pid, k, d):
        if k != "pick" or d not in BEATS or pid in self.pick or self.over:
            return
        self.pick[pid] = d
        if len(self.pick) < 2:
            return self.ctx.send("all", "state", self._state())
        a, b = self.ids
        win = a if BEATS[self.pick[a]] == self.pick[b] else b if BEATS[self.pick[b]] == self.pick[a] else None
        if win is not None:
            self.score[win] += 1
        last = {"picks": dict(self.pick), "winner": win}
        self.pick, self.round = {}, self.round + 1
        self.over = max(self.score.values()) >= 2
        self.ctx.send("all", "state", self._state(last))
        if self.over:
            self.ctx.end()

    def on_leave(self, pid):
        if not self.over:
            self.over = True
            other = next((i for i in self.ids if i != pid), None)
            if other is not None:
                self.score[other] = 2
            self.ctx.send("all", "state", self._state())
            self.ctx.end()
