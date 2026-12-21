# coding: utf-8
"""Tests du serveur du quiz (api.py), sans réseau : _http est remplacé par de fausses réponses.
    python tests/test_quiz.py"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import types
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from core import i18n  # noqa: E402

i18n.reset()                                   # les vrais textes de lang/ : les noms de catégories en viennent
spec = importlib.util.spec_from_file_location("quiz_api", os.path.join(HERE, "..", "services", "games", "games", "quiz", "api.py"))
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)
api.API_GAP = 0
api.START_EVERY = 0
os.environ["QUIZ_TR_CHAIN"] = "mymemory"                  # les premiers tests ne regardent que MyMemory ; la chaîne complète a sa section plus bas
os.environ["QUIZ_ARGOS_AUTO"] = "0"                       # jamais de téléchargement de modèle pendant les tests
real_argos_engine = api._argos_engine

fails = []


def check(name, cond):
    print(("  ok   " if cond else "  FAIL ") + name)
    if not cond:
        fails.append(name)


def q(i, diff="medium", cat="Geography"):
    enc = urllib.parse.quote
    return {"category": enc(cat), "type": "multiple", "difficulty": diff, "question": enc(f"Question number {i}?"), "correct_answer": enc(f"Right {i}"),
            "incorrect_answers": [enc(f"Wrong {i}a"), enc(f"Wrong {i}b"), enc(f"Wrong {i}c")]}


calls, state = [], {"code": 0, "quota": False, "tr_fail": False, "have": 50, "lingva_down": set(), "argos": True}


class FakeArgos:
    def translate(self, text):
        return "AR " + text


api._argos_engine = lambda lang="fr": FakeArgos() if state["argos"] else None


def fake_http(url, timeout=20, max_bytes=2_000_000, data=None, headers=None):
    calls.append(url)
    if "opentdb.com" in url:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        amount = int(qs["amount"][0])
        if state["code"]:
            return json.dumps({"response_code": state["code"], "results": []}).encode()
        if amount > state["have"]:
            return json.dumps({"response_code": 1, "results": []}).encode()
        diff = qs.get("difficulty", ["medium"])[0]
        return json.dumps({"response_code": 0, "results": [q(i, diff) for i in range(amount)]}).encode()
    if "/api/v1/en/fr/" in url:
        host = url.split("/api/v1")[0]
        calls.append("lingva " + host)
        if host in state["lingva_down"]:
            raise api.QuizError("net", 502)
        return json.dumps({"translation": "LG " + urllib.parse.unquote(url.split("/api/v1/en/fr/")[1])}).encode()
    if "mymemory" in url:
        if state["tr_fail"]:
            raise api.QuizError("net", 502)
        text = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["q"][0]
        if state["quota"]:
            return json.dumps({"responseData": {"translatedText": "MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS FOR TODAY"}, "responseStatus": 429, "quotaFinished": True}).encode()
        target = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["langpair"][0].split("|")[1].upper()
        return json.dumps({"responseData": {"translatedText": target + " " + text.replace("&", "&amp;")}, "responseStatus": 200}).encode()
    raise AssertionError(url)


api._http = fake_http
tmp = tempfile.mkdtemp()
submitted = []


def ctx(uid=1, lang="fr"):
    return types.SimpleNamespace(user=types.SimpleNamespace(id=uid, pseudo="t", is_guest=False), lang=lang, gid="quiz", data_dir=tmp, max_score=6000,
                                 submit_score=lambda n: submitted.append(n) or n, t=lambda key: i18n.get(key, lang))


def call(c, action, **data):
    out = api.handle(c, action, data)
    return out if isinstance(out, tuple) else (out, 200)


def settings(**kw):
    return {"category": 22, "difficulty": "medium", "count": 5, "timer": 0, **kw}


print("config")
r, st = call(ctx(), "config")
check("24 catégories, noms français", len(r["categories"]) == 24 and r["categories"][0]["name"] == "Culture générale" and r["translated"])
r, st = call(ctx(lang="en"), "config")
check("noms anglais, pas de traduction", r["categories"][0]["name"] == "General Knowledge" and not r["translated"])

print("démarrage")
check("réglage refusé", call(ctx(), "start", **settings(count=7))[1] == 400 and call(ctx(), "start", **settings(category=99))[1] == 400 and call(ctx(), "start", **settings(difficulty="x"))[1] == 400)
r, st = call(ctx(), "start", **settings())
check("première question reçue", st == 200 and r["n"] == 1 and r["of"] == 5 and len(r["choices"]) == 4 and r["cat"] == "Géographie")
check("la bonne réponse n'est jamais envoyée", "answer" not in r and "right" not in r and "correct" not in json.dumps(r).lower())
check("traduite en français", not r["en"] and r["q"].startswith("FR ") and all(c.startswith("FR ") for c in r["choices"]))
check("une seule requête Open Trivia DB (50 questions en réserve)", sum("opentdb" in u for u in calls) == 1)
n_before = len(calls)
call(ctx(), "start", **settings())
check("la réserve évite une 2e requête Open Trivia DB", sum("opentdb" in u for u in calls) == 1)
check("le cache disque évite de retraduire", os.path.exists(os.path.join(tmp, "tr_fr.json")))

print("réponses et points")
c = ctx()
r, _ = call(c, "start", **settings(timer=0))
sess = api._sessions[1]
right = sess["qs"][0]["answer"]
a, st = call(c, "answer", n=1, choice=right)
check("bonne réponse : 150 points (moyenne, sans chrono)", a["ok"] and a["points"] == 150 and a["speed"] == 0 and a["right"] == right)
a2, _ = call(c, "answer", n=1, choice=(right + 1) % 4)
check("renvoyer la réponse ne compte pas deux fois", a2 == a and api._sessions[1]["score"] == 150)
check("réponse hors question refusée", call(c, "answer", n=3, choice=0)[1] == 400)
r, _ = call(c, "next", n=2)
check("question suivante", r["n"] == 2 and r["score"] == 150)
r_again, _ = call(c, "next", n=2)
check("« Réessayer » rend la même question, mélangée une seule fois", r_again == r)
a, _ = call(c, "answer", n=2, choice=(api._sessions[1]["qs"][1]["answer"] + 1) % 4)
check("mauvaise réponse : 0 point, bonne réponse révélée", not a["ok"] and a["points"] == 0 and a["right"] == api._sessions[1]["qs"][1]["answer"])
call(c, "next", n=3)
a, _ = call(c, "answer", n=3, choice=None)
check("« Passer » = 0 point, pas un temps écoulé", a["skipped"] and not a["timeout"] and a["points"] == 0)
call(c, "next", n=4)
a, _ = call(c, "answer", n=4, choice=None, timeout=True)
check("sans chrono, le drapeau « temps écoulé » du client est ignoré", a["skipped"] and not a["timeout"])
check("on ne saute pas une question", call(c, "next", n=6)[1] == 400)
call(c, "next", n=5)
call(c, "answer", n=5, choice=api._sessions[1]["qs"][4]["answer"])
f, _ = call(c, "next", n=6)
check("fin de partie : score, bonnes réponses, à revoir", f["final"] and f["score"] == 300 and f["correct"] == 2 and f["total"] == 5 and len(f["missed"]) == 3 and f["best"] == 300)
check("score enregistré une seule fois", submitted == [300])
f2, _ = call(c, "next", n=6)
check("« Réessayer » de la fin rend le même résultat sans réenregistrer", f2 == f and submitted == [300])

print("chrono")
c = ctx(uid=2)
call(c, "start", **settings(difficulty="hard", timer=20))
s = api._sessions[2]
call(c, "ready", n=1)
s["t0"] = time.time() - 5
a, _ = call(c, "answer", n=1, choice=s["qs"][0]["answer"])
check("bonus de rapidité à 5 s sur 20 s : 200 + 75 % de 100", a["ok"] and a["speed"] == 75 and a["points"] == 275)
call(c, "next", n=2)
s = api._sessions[2]
s["t0"] = time.time() - 25
a, _ = call(c, "answer", n=2, choice=s["qs"][1]["answer"])
check("trop tard (au-delà de 20 s + tolérance) : 0 point", not a["ok"] and a["timeout"] and a["points"] == 0)
call(c, "next", n=3)
a, _ = call(c, "answer", n=3, choice=None, timeout=True)
check("chrono arrivé à zéro côté client : temps écoulé", a["timeout"] and not a["skipped"])
call(c, "next", n=4)
s = api._sessions[2]
s["t0"] = time.time() - 21
a, _ = call(c, "answer", n=4, choice=s["qs"][3]["answer"])
check("tolérance réseau de 1,5 s", a["ok"] and a["speed"] == 0)
call(c, "next", n=5)
s = api._sessions[2]
t_sent = s["t0"]
s["t0"] = time.time() - 30
call(c, "ready", n=5)
check("« ready » : chrono recalé au plus 3 s après l'envoi", s["t0"] <= time.time() - 30 + 3.1)

print("tirage")
api._pools.clear(); api._seen.clear()
ids = set()
for i in range(2):
    call(ctx(uid=3), "start", **settings(count=20, category=0, difficulty="any"))
    ids |= {x["q"] for x in api._sessions[3]["qs"]}
check("2 parties de 20 sur 50 : pas de doublon tant que la réserve suffit", len(ids) == 40)

print("catégorie peu fournie")
api._pools.clear()
state["have"] = 15
r, st = call(ctx(uid=4), "start", **settings(category=29, difficulty="hard", count=20))
check("Open Trivia DB refuse 50 : on réessaie plus petit, partie plus courte", st == 200 and r["of"] == 15)
state["have"] = 0
api._pools.clear()
r, st = call(ctx(uid=4), "start", **settings(category=30, difficulty="hard"))
check("aucune question : erreur claire", st == 503 and r["error"] == "no_questions")
state["have"] = 50

print("pannes Open Trivia DB")
api._pools.clear()
state["code"] = 5
r, st = call(ctx(uid=5), "start", **settings())
check("trop de requêtes (code 5) : 429, pas de plantage", st == 429 and r["error"] == "busy")
state["code"] = 0
r, st = call(ctx(uid=5), "start", **settings())
check("puis tout repart", st == 200)
api._pools[(22, "medium")]["at"] = 0                      # réserve périmée
state["code"] = 5
r, st = call(ctx(uid=5), "start", **settings())
check("réserve périmée + panne : on sert quand même la vieille réserve", st == 200)
state["code"] = 0

print("traduction : MyMemory seul (quota, panne)")
api._pools.clear(); api._tr.update(cache={}, dirty=set()); api._cool.clear()
shutil.rmtree(tmp); os.makedirs(tmp)
state["quota"] = True
r, st = call(ctx(uid=6), "start", **settings())
check("quota atteint : question servie en anglais, signalée", st == 200 and r["en"] and r["q"].startswith("Question number"))
check("quota atteint : MyMemory mis de côté 15 min", api._cool["mymemory"] - time.time() > 800)
n = len(calls)
call(ctx(uid=6), "start", **settings())
check("quota atteint : on ne martèle pas le service", not any("mymemory" in u for u in calls[n:]))
state["quota"] = False
api._cool.clear()
r, st = call(ctx(uid=6), "start", **settings())
check("le quota revient : traduction de nouveau", not r["en"] and r["q"].startswith("FR "))
r, st = call(ctx(uid=6, lang="en"), "start", **settings())
check("langue anglaise : aucune traduction demandée", not r["en"] and r["q"].startswith("Question number"))
shutil.rmtree(tmp); os.makedirs(tmp); api._tr.update(cache={}, dirty=set()); api._cool.clear()     # cache vide : rien à relire
state["tr_fail"] = True
api._sessions.clear()
r, st = call(ctx(uid=7), "start", **settings(category=0, difficulty="easy"))
check("traduction en panne (réseau) : anglais, partie jouable", st == 200 and r["en"])
state["tr_fail"] = False
api._cool.clear()
call(ctx(uid=7), "start", **settings(category=0, difficulty="easy"))
api._tr.update(cache={})
check("cache disque relu après redémarrage", len(api._cache(ctx())) > 0)
check("nombres et années non traduits", api._worth("1984") is False and api._worth("Paris") is True)

print("traduction : la chaîne Lingva -> MyMemory -> Argos")


def fresh(chain="lingva,mymemory,argos", lingva="https://l1.test,https://l2.test", **st_):
    shutil.rmtree(tmp); os.makedirs(tmp)
    api._tr.update(cache={}, dirty=set()); api._cool.clear(); api._pools.clear(); api._sessions.clear(); calls.clear()
    os.environ["QUIZ_TR_CHAIN"], os.environ["QUIZ_LINGVA_URLS"] = chain, lingva
    state.update(quota=False, tr_fail=False, argos=True, lingva_down=set())
    state.update(st_)


def play(uid=20, **kw):
    r, st = call(ctx(uid=uid), "start", **settings(**kw))
    qs = api._sessions[uid]["qs"]
    return st, qs, {p for p in ("LG ", "FR ", "AR ") if all(x["q"].startswith(p) for x in qs)}


fresh()
st, qs, prefix = play()
check("tout va bien : les bénévoles (Lingva) passent en premier", prefix == {"LG "} and not any("mymemory" in u for u in calls))
check("Lingva : les réponses sont traduites aussi", all(w.startswith("LG ") for x in qs for w in [x["right"], *x["wrong"]]))

fresh(lingva_down={"https://l1.test"})
st, qs, prefix = play()
check("un serveur Lingva en panne : le suivant le remplace, rien ne reste en anglais", prefix == {"LG "} and not any(x["en"] for x in qs))

fresh(lingva_down={"https://l1.test", "https://l2.test"})
st, qs, prefix = play()
check("tous les Lingva en panne : MyMemory prend le relais", prefix == {"FR "})
lg_before = sum(u.startswith("lingva") for u in calls)
shutil.rmtree(tmp); os.makedirs(tmp); api._tr.update(cache={}, dirty=set())                  # mêmes textes à retraduire
st, qs, prefix = play(uid=21)
check("Lingva mis de côté : les textes suivants ne l'attendent plus", prefix == {"FR "} and sum(u.startswith("lingva") for u in calls) == lg_before)
check("serveurs Lingva en échec mis de côté 2 min", all(0 < api._cool["lingva:" + h] - time.time() <= 121 for h in ("https://l1.test", "https://l2.test")))

fresh(lingva_down={"https://l1.test", "https://l2.test"}, quota=True)
st, qs, prefix = play()
check("Lingva en panne + quota MyMemory atteint : la bibliothèque locale (Argos) sauve la partie", prefix == {"AR "} and not any(x["en"] for x in qs))
check("MyMemory mis de côté 15 min", api._cool["mymemory"] - time.time() > 800)

fresh(lingva_down={"https://l1.test", "https://l2.test"}, quota=True, argos=False)
st, qs, prefix = play()
check("toute la chaîne en échec : questions en anglais, partie jouable", st == 200 and not prefix and all(x["en"] for x in qs))
state["argos"] = True
api._cool.clear()
st, qs, prefix = play(uid=22)
check("les traducteurs sont réessayés une fois les délais passés", prefix == {"AR "})

fresh(chain="argos,mymemory")
st, qs, prefix = play()
check("QUIZ_TR_CHAIN : on peut mettre la bibliothèque locale en premier", prefix == {"AR "} and not any(u.startswith("lingva") or "mymemory" in u for u in calls))
os.environ["QUIZ_TR_CHAIN"] = "bogus, ARGOS ,argos,,lingva"
check("QUIZ_TR_CHAIN : noms inconnus ignorés, doublons retirés, casse indifférente", api._chain() == ["argos", "lingva"])
os.environ["QUIZ_TR_CHAIN"] = "bogus"
check("QUIZ_TR_CHAIN : rien de valable = chaîne par défaut", api._chain() == ["lingva", "mymemory", "argos"])
fresh(chain="libre,argos")
st, qs, prefix = play()
check("« libre » sans QUIZ_LIBRE_URL : sauté sans bruit", prefix == {"AR "})
check("Argos absent ou modèle pas installé : None, sans planter ni télécharger", real_argos_engine("fr") is None or hasattr(real_argos_engine("fr"), "translate"))

fresh(chain="lingva", lingva="ftp://nope, javascript:alert(1)")
st, qs, prefix = play()
check("adresses Lingva invalides ignorées", st == 200 and all(x["en"] for x in qs) and not any(u.startswith("lingva") for u in calls))

print("sécurité")
check("pas de partie : actions refusées", call(ctx(uid=99), "answer", n=1, choice=0)[1] == 400 and call(ctx(uid=99), "next", n=2)[1] == 400)
check("action inconnue", call(ctx(uid=6), "nope")[1] == 404)
check("choix hors limites traité comme « passé »", call(ctx(uid=8), "start", **settings())[1] == 200 and call(ctx(uid=8), "answer", n=1, choice=9)[0]["skipped"])
check("score maximal borné", api.MAX_SCORE == 6000)

print("une autre langue : l'espagnol")
os.environ["QUIZ_TR_CHAIN"] = "mymemory"; os.environ.pop("QUIZ_LINGVA_URLS", None)
api._pools.clear(); api._cool.clear(); api._sessions.clear(); calls.clear()
r, st = call(ctx(uid=30, lang="es"), "start", **settings())
check("espagnol : question traduite vers l'espagnol, catégorie dans sa langue", st == 200 and not r["en"] and r["q"].startswith("ES ") and r["cat"] == "Geografía")
check("espagnol : cache disque à part (tr_es.json)", os.path.exists(os.path.join(tmp, "tr_es.json")))
r = call(ctx(lang="es"), "config")[0]
check("espagnol : catégories traduites et traduction annoncée", r["categories"][0]["name"] == "Cultura general" and r["translated"])
check("langue sans texte de catégorie : le nom anglais de l'API", call(ctx(lang="de"), "config")[0]["categories"][0]["name"] in ("General Knowledge", "Allgemeinwissen"))
check("anglais : pas de traduction", not call(ctx(lang="en"), "config")[0]["translated"])

shutil.rmtree(tmp, ignore_errors=True)
print("\n" + ("TOUT EST BON" if not fails else f"{len(fails)} ÉCHEC(S) : " + ", ".join(fails)))
sys.exit(1 if fails else 0)
