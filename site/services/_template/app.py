# coding: utf-8
from flask import render_template

# from core.web import require   # pour réserver une route à un droit nommé


def register(app, svc):
    @app.get("/")
    def index():
        return render_template("index.html")
