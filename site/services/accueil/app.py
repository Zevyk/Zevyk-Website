# coding: utf-8
"""Service d'accueil : une tuile par service accessible à l'utilisateur."""
from flask import g, render_template

from core import registry


def register(app, svc):
    @app.get("/")
    def index():
        tiles = [s for s in registry.visible_for(g.user) if s.id != svc.id]
        return render_template("index.html", tiles=tiles)
