# coding: utf-8
"""Accueil : une tuile par service accessible, plus les annonces, sondages et questions de la communauté.

Qui peut quoi :
  invité        voit les annonces, les sondages (résultats) et les questions ; ne vote pas, ne répond pas
  membre        vote une fois par sondage (définitif), répond une fois par question ; ne voit jamais les réponses des autres
  moderator     comme un membre, et lit les réponses aux questions (lecture seule, droit « announce.answers »)
  admin, owner  créent et retirent les publications, suppriment des réponses (droit « announce.manage »)
Chaque publication a une date de fin ; une publication terminée disparaît de l'accueil. Le staff garde les 10 dernières
(avec les résultats des sondages et les réponses) ; un admin peut les supprimer pour de bon."""
import json
import logging
import os
import sys
import time
from collections import deque

from flask import g, jsonify, render_template, request

from core import config, i18n, registry
from core.web import can, require

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from announce_lib import store as an  # noqa: E402

log = logging.getLogger("accueil")

_JS = ("add", "new_title", "lbl_title", "lbl_question", "lbl_text", "lbl_option", "add_option", "lbl_expiry", "d1", "d3", "d7",
       "d30", "d_custom", "publish", "cancel", "published", "removed", "remove", "confirm_remove", "vote_hint", "guest_vote",
       "guest_answer", "your_vote", "answer_ph", "answer_lbl", "send", "answered", "show_answers", "hide_answers", "no_answers",
       "delete", "confirm_delete", "deleted", "confirm_delete_post", "deleted_post", "readonly_note", "ended", "st_removed", "st_expired", "exp_d1", "exp_dn",
       "exp_h", "exp_soon", "voted", "sent", "votes_one", "votes_other", "answers_one", "answers_other", "loading")
_KINDS = ("announcement", "poll", "question")
_ERR = ("generic", "guest", "forbidden", "not_found", "empty", "too_long", "too_many", "too_fast", "bad_kind", "bad_expiry",
        "bad_options", "bad_option", "bad_request", "already_voted", "already_answered", "closed", "still_active")
RATE_MAX, RATE_WINDOW = 20, 60
_hits = {}


def _strings(lang):
    out = {k: i18n.t("accueil.js." + k, lang) for k in _JS}
    out["kind"] = {k: i18n.t("accueil.kind." + k, lang) for k in _KINDS}
    out["err"] = {k: i18n.t("accueil.err." + k, lang) for k in _ERR}
    return out


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise an.AnnounceError("bad_request")


def _is_guest(user):
    return user.is_guest or user.role == "guest"


def _member():
    if _is_guest(g.user):
        raise an.AnnounceError("guest", 403)


def _limit():
    """Anti-spam : au plus RATE_MAX écritures par minute et par compte."""
    now = time.time()
    q = _hits.setdefault(g.user.id, deque())
    while q and q[0] < now - RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_MAX:
        raise an.AnnounceError("too_fast", 429)
    q.append(now)


def register(app, svc):
    st = an.Store(os.path.join(config.DATA_DIR, "accueil"))

    @app.errorhandler(an.AnnounceError)
    def _announce_error(e):
        return jsonify(error=e.code), e.status

    @app.get("/")
    def index():
        tiles = [s for s in registry.visible_for(g.user) if s.id != svc.id]
        return render_template("index.html", tiles=tiles, strings=json.dumps(_strings(g.lang), ensure_ascii=False),
                               member=not _is_guest(g.user), manage=can("announce.manage"), answers=can("announce.answers"))

    @app.get("/api/feed")
    def feed():
        now = time.time()
        with st.tx() as c:
            data = st.feed(c, g.user.id, now, can("announce.answers"))
        data["now"] = now
        return jsonify(data)

    @app.post("/api/posts")
    @require("announce.manage")
    def create():
        d = _body()
        _limit()
        now = time.time()
        end = an.expiry(d.get("days"), d.get("until"), now)
        with st.tx() as c:
            pid = st.create(c, d.get("kind"), d.get("title"), d.get("body"), d.get("options"), end, g.user.id, g.user.pseudo, now)
        log.info("publication %s (%s) créée par %s", pid, d.get("kind"), g.user.pseudo)
        return jsonify(ok=True, id=pid)

    @app.post("/api/posts/<int:pid>/remove")
    @require("announce.manage")
    def remove(pid):
        with st.tx() as c:
            st.remove(c, pid, time.time())
        log.info("publication %s retirée par %s", pid, g.user.pseudo)
        return jsonify(ok=True)

    @app.post("/api/posts/<int:pid>/delete")
    @require("announce.manage")
    def delete_post(pid):
        with st.tx() as c:
            st.delete(c, pid, time.time())
        log.info("publication %s supprimée par %s", pid, g.user.pseudo)
        return jsonify(ok=True)

    @app.post("/api/posts/<int:pid>/vote")
    def vote(pid):
        _member()
        _limit()
        option = _int(_body().get("option"))
        with st.tx() as c:
            st.vote(c, pid, g.user.id, option, time.time())
        return jsonify(ok=True)

    @app.post("/api/posts/<int:pid>/answer")
    def answer(pid):
        _member()
        _limit()
        with st.tx() as c:
            st.answer(c, pid, g.user.id, g.user.pseudo, _body().get("body"), time.time())
        return jsonify(ok=True)

    @app.get("/api/posts/<int:pid>/answers")
    @require("announce.answers")
    def answers(pid):
        with st.tx() as c:
            return jsonify(answers=st.answers(c, pid))

    @app.post("/api/answers/<int:aid>/delete")
    @require("announce.manage")
    def delete_answer(aid):
        with st.tx() as c:
            st.delete_answer(c, aid)
        log.info("réponse %s supprimée par %s", aid, g.user.pseudo)
        return jsonify(ok=True)
