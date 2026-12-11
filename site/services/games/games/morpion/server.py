# coding: utf-8
"""Règles du morpion (côté serveur : le client n'envoie que « je joue la case i »)."""
LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))


class Game:
    def __init__(self, ctx):
        self.ctx = ctx
        ids = [p["id"] for p in ctx.players[:2]]
        if ctx.round % 2 == 0:                     # revanche : l'autre joueur commence
            ids.reverse()
        a, b = ids
        self.marks, self.turn = {a: "X", b: "O"}, a
        self.board, self.over, self.winner = [""] * 9, False, None

    def _state(self):
        return {"board": self.board, "turn": self.turn, "marks": self.marks, "over": self.over, "winner": self.winner}

    def on_connect(self, pid):
        self.ctx.send(pid, "state", self._state())

    def on_message(self, pid, k, d):
        if k != "play" or self.over or pid != self.turn or isinstance(d, bool) or not isinstance(d, int):
            return
        if not 0 <= d < 9 or self.board[d]:
            return
        self.board[d] = self.marks[pid]
        if any(all(self.board[i] == self.marks[pid] for i in line) for line in LINES):
            self.over, self.winner = True, pid
        elif all(self.board):
            self.over = True
        else:
            self.turn = next(i for i in self.marks if i != pid)
        self.ctx.send("all", "state", self._state())
        if self.over:
            self.ctx.end()

    def on_leave(self, pid):
        if not self.over:
            self.over = True
            self.winner = next((i for i in self.marks if i != pid), None)
            self.ctx.send("all", "state", self._state())
            self.ctx.end()
