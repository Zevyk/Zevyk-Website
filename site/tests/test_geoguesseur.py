# coding: utf-8
"""Tests du serveur du géoguesseur (api.py), sans réseau : _http est remplacé par de fausses réponses.
    python tests/test_geoguesseur.py"""
import importlib.util
import io
import json
import shutil
import os
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("geo_api", os.path.join(HERE, "..", "services", "games", "games", "geoguesseur", "api.py"))
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)

fails = []


def check(name, cond):
    print(("  ok   " if cond else "  FAIL ") + name)
    if not cond:
        fails.append(name)


def square(x, y, s=10):
    return [[x, y], [x + s, y], [x + s, y + s], [x, y + s], [x, y]]


def country(code, name_en, name_fr, x, y, s=10, pop=1e7):
    return {"type": "Feature", "properties": {"ISO_A2_EH": code, "NAME_EN": name_en, "NAME_FR": name_fr, "POP_EST": pop, "LABEL_X": x + s / 2, "LABEL_Y": y + s / 2},
            "geometry": {"type": "Polygon", "coordinates": [square(x, y, s)]}}


# 24 pays carrés sur une grille 8 x 3 (le minimum pour que la carte soit jugée valide) + un sans code et l'Antarctique.
# Continents : ligne du haut = Europe, milieu = Asie, bas = Afrique ; FR et DE sont voisins en Europe.
feats = [country(f"Z{chr(65 + i)}", f"Land{i}", f"Pays{i}", -170 + (i % 8) * 40, -30 + (i // 8) * 30) for i in range(24)]
for i, f in enumerate(feats):
    f["properties"]["CONTINENT"] = ["Europe", "Asia", "Africa"][i // 8]
feats[0]["properties"]["ISO_A2_EH"] = "FR"
feats[1]["properties"]["ISO_A2_EH"] = "DE"
feats[1]["geometry"]["coordinates"] = [square(-160, -30)]          # DE touche FR (frontière commune à x = -160)
feats[1]["properties"]["LABEL_X"], feats[1]["properties"]["LABEL_Y"] = -155, -25
feats.append(country("-99", "Nowhere", "Nulle part", 100, 60))
feats.append(country("AQ", "Antarctica", "Antarctique", 0, -80))
GEOJSON = json.dumps({"type": "FeatureCollection", "features": feats}).encode()
BYCC = {f["properties"]["ISO_A2_EH"]: f for f in feats}

from PIL import Image  # noqa: E402

buf = io.BytesIO()
im = Image.new("RGB", (64, 48), (200, 30, 30))
exif = Image.Exif()
exif[0x8825] = {1: "N"}                         # un bloc GPS qui ne doit PAS survivre
im.save(buf, "JPEG", exif=exif)
JPEG = buf.getvalue()

calls = []


def fake_http(url, timeout=25, max_bytes=8_000_000, headers=None):
    calls.append(url)
    if "natural-earth" in url:
        return GEOJSON
    if "query.wikidata.org" in url:
        q = urllib_unquote(url)
        cc = q.split('wdt:P297 "')[1][:2]
        p = BYCC[cc]["properties"]
        # 20 monuments au centre du pays, plus un « faux » de l'autre côté du monde (Wikidata se trompe de pays : doit être écarté)
        rows = [{"item": {"value": "http://www.wikidata.org/entity/Q%d" % (100 + i)}, "itemLabel": {"value": "Monument %d" % i},
                 "image": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/Photo%%20%d.jpg" % i},
                 "coord": {"value": "Point(%s %s)" % (p["LABEL_X"], p["LABEL_Y"])}} for i in range(20)]
        rows.append({"item": {"value": "http://www.wikidata.org/entity/Q999"}, "itemLabel": {"value": "Faux"},
                     "image": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/Faux.jpg"}, "coord": {"value": "Point(179 80)"}})
        return json.dumps({"results": {"bindings": rows}}).encode()
    if "Special:FilePath" in url:
        return JPEG
    if "w/api.php" in url:
        return json.dumps({"query": {"pages": [{"imageinfo": [{"extmetadata": {"Artist": {"value": "<a href='x'>Jean  Dupont</a>"}, "LicenseShortName": {"value": "CC BY-SA 4.0"}}}]}]}}).encode()
    raise api.GeoError("net", 502)


def urllib_unquote(u):
    import urllib.parse
    return urllib.parse.unquote_plus(u)


api._http = fake_http
os.environ["GEO_NO_WARM"] = "1"
tmp = tempfile.mkdtemp()
submitted = []


def make_ctx(uid="u1", folder=tmp):
    user = types.SimpleNamespace(id=uid, pseudo="Test", is_guest=False)
    return types.SimpleNamespace(user=user, lang="fr", gid="geoguesseur", data_dir=os.path.join(folder, "geo"), max_score=api.MAX_SCORE,
                                 submit_score=lambda n: (submitted.append(n), n)[1])


ctx = make_ctx()


def call(action, data=None, c=None):
    out = api.handle(c or ctx, action, data or {})
    return out if isinstance(out, tuple) else (out, 200)


print("carte du monde")
r, st = call("world")
check("première demande : préparation en cours", st == 200 and r.get("warming") is True)
for _ in range(100):
    r, st = call("world")
    if not r.get("warming"):
        break
    time.sleep(0.05)
check("carte prête", "countries" in r and r["w"] == 1000)
codes = [c["c"] for c in r["countries"]]
check("24 pays, sans l'Antarctique ni le territoire sans code", len(codes) == 24 and "AQ" not in codes and "-9" not in " ".join(codes))
check("noms fr/en et tracé", all(c["fr"] and c["en"] and c["d"].startswith("M") and len(c["pt"]) == 2 for c in r["countries"]))
check("les réponses ne sont pas dans la carte (pas de coordonnées géographiques de villes)", "rings" not in json.dumps(r))
check("carte mise en cache sur disque", os.path.isfile(os.path.join(ctx.data_dir, "world.json")))
check("continents lus dans la carte", {c: api._world.countries[c]["k"] for c in ("FR", "DE")} == {"FR": "eu", "DE": "eu"} and api._world.countries["ZJ"]["k"] == "as")
check("point dans un pays / dehors", api._world.locate("FR", -165, -25) and not api._world.locate("FR", 0, 0) and not api._world.locate("XX", 0, 0))
check("pays frontaliers déduits de la géométrie (et symétriques)", api._world.countries["FR"]["nb"] == ["DE"] and api._world.countries["DE"]["nb"] == ["FR"]
      and all(not api._world.countries[c]["nb"] for c in codes if c not in ("FR", "DE")))
check("distance jusqu'à un pays : 0 dedans, ~ bord à bord dehors", api._world.km_to("FR", -165, -25) == 0 and 1400 < api._world.km_to("FR", -145, -25) < 1700)
check("distance lointaine : grand cercle", 9000 < api._world.km_to("FR", 20, 40) < 20000)

print("partie complète (monuments)")
r, st = call("start")
check("start : manche 1/5, image, pas de pays ni de lieu", st == 200 and r["round"] == 1 and r["of"] == 5 and r["image"].startswith("/api/g/geoguesseur/media/")
      and not {"country", "place", "credit", "lon", "lat", "kind"} & set(r))
token = r["image"].rsplit("/", 1)[-1]
got = api.media(ctx, token)
check("image servie au bon joueur, en JPEG", got is not None and got[1] == "image/jpeg" and got[0][:3] == b"\xff\xd8\xff")
check("métadonnées GPS retirées de l'image", b"GPS" not in got[0] and Image.open(io.BytesIO(got[0])).getexif().get(0x8825) is None)
check("image refusée à un autre joueur", api.media(make_ctx("u2"), token) is None)
check("jeton inconnu refusé", api.media(ctx, "nope") is None)
check("le faux monument (hors du pays) n'est jamais tiré", all("Faux" not in u for u in calls if "Special:FilePath" in u))
r2, st2 = call("start")
check("deux démarrages rapprochés : 429", st2 == 429)
api._last_start.clear()
sess = api._sessions["u1"]
real = sess["cur"]["country"]
cont = api._world.countries[real]["k"]
r, st = call("guess", {"country": "zz"})
check("pays inconnu refusé", st == 400)
r, st = call("next")
check("manche suivante avant d'avoir répondu : refusé", st == 400)
same = next(c for c in codes if c != real and api._world.countries[c]["k"] == cont and c not in api._world.countries[real]["nb"])
r, st = call("guess", {"country": same})
check("mauvais pays, bon continent, pas frontalier : 500 + distance, pas de bonus de rapidité", st == 200 and not r["ok"] and r["country_pts"] == 0 and r["border_pts"] == 0 and not r["border"]
      and r["continent_pts"] == 500 and r["continent_ok"] and 0 <= r["distance_pts"] < 2000 and r["speed_pts"] == 0 and r["points"] == 500 + r["distance_pts"] and r["correct"] == real and r["distance"] > 0)
check("crédit de la photo", r["credit"]["author"] == "Jean Dupont" and r["credit"]["license"] == "CC BY-SA 4.0" and r["place"].startswith("Monument"))
check("la manche suivante est préparée pendant la réflexion", "pre" in sess)
r, st = call("guess", {"country": same})
check("répondre deux fois : refusé", st == 400)
total = r0 = 0
total = 1000 + sess["results"][0]["points"] - 1000
for n in range(2, 6):
    before = len([u for u in calls if "Special:FilePath" in u])
    r, st = call("next")
    check(f"manche {n}", st == 200 and r["round"] == n)
    real = api._sessions["u1"]["cur"]["country"]
    if n == 2:
        other = next(c for c in codes if api._world.countries[c]["k"] != api._world.countries[real]["k"])
        r, st = call("guess", {"country": other})
        check("mauvais continent : pas de bonus continent, pas de rapidité", r["continent_pts"] == 0 and not r["continent_ok"] and r["country_pts"] == 0 and r["points"] == r["distance_pts"])
    else:
        r, st = call("guess", {"country": real})
        check(f"manche {n} : pays exact et rapide = 5 000", r["ok"] and r["points"] == 5000 and (r["country_pts"], r["border_pts"], r["continent_pts"], r["distance_pts"], r["speed_pts"]) == (2000, 0, 500, 2000, 500) and r["distance"] == 0)
    total += r["points"]
r, st = call("next")
check("fin : total calculé et enregistré par le serveur", r.get("final") and r["score"] == sum(x["points"] for x in r["results"]) == submitted[-1] )
check("aucun maximum de points dans les réponses", "max" not in r and not any("max" in x for x in (call("world")[0],)))
check("pays tous différents dans la partie", len({x["c"] for x in r["results"]}) == 5)
check("images oubliées à la fin", api.media(ctx, token) is None)
r, st = call("guess", {"country": "FR"})
check("plus de partie en cours : 409", st == 409)

print("points")
check("pays exact rapide : bon pays + continent + distance + rapidité", api._score(True, False, True, 0, 2) == (2000, 0, 500, 2000, 500))
check("pays frontalier : bonus frontalier + continent + distance, jamais de rapidité", api._score(False, True, True, 850, 1) == (0, 1000, 500, 1135, 0))
check("frontalier d'un autre continent : le bonus frontalier reste", api._score(False, True, False, 300, 9)[1:3] == (1000, 0))
check("le bon pays ne cumule pas bonus bon pays et frontalier", api._score(True, True, True, 0, 9)[1] == 0)
check("autre continent, loin : presque rien", sum(api._score(False, False, False, 8000, 1)) < 20)
check("la distance décroît", api._score(False, False, True, 100)[3] > api._score(False, False, True, 1000)[3] > api._score(False, False, True, 5000)[3])
check("rapidité : plein jusqu'à 5 s, dégressif, nul à 60 s", api._score(True, False, True, 0, 5)[4] == 500 and 0 < api._score(True, False, True, 0, 30)[4] < 500
      and api._score(True, False, True, 0, 60)[4] == 0 and api._score(True, False, True, 0, 200)[4] == 0)
check("borne technique = max_score du jeu", api.MAX_SCORE == json.load(open(os.path.join(HERE, "..", "services", "games", "games", "geoguesseur", "game.json")))["max_score"] == 25000)
api._last_start.clear()
cb = make_ctx("b1")
call("start", c=cb)
sb = api._sessions["b1"]
sb["cur"].update(country="FR", lon=-165, lat=-25)
r, st = call("guess", {"country": "DE"}, c=cb)
check("pays frontalier trouvé : 1000 + continent 500 + distance, pas de bonus bon pays", r["border"] and not r["ok"] and r["border_pts"] == 1000
      and r["country_pts"] == 0 and r["continent_pts"] == 500 and r["distance_pts"] > 1000 and r["speed_pts"] == 0 and r["points"] == 1500 + r["distance_pts"])

print("chrono : démarre quand l'image est affichée")
api._last_start.clear()
cc_ = make_ctx("t1")
call("start", c=cc_)
st_ = api._sessions["t1"]
st_["cur"].update(country="FR", lon=-165, lat=-25)
st_["t0"] -= 40                                         # l'image a été préparée il y a 40 s (réseau très lent)
r, _ = call("ready", {"round": 2}, c=cc_)
check("« ready » d'une autre manche ignoré", st_["ready"] is False)
t0_before = st_["t0"]
r, _ = call("ready", {"round": 1}, c=cc_)
check("« ready » : le chrono repart, mais au plus 10 s après l'envoi de l'image", st_["ready"] and t0_before < st_["t0"] <= t0_before + api.READY_MAX_S + 0.1)
t1 = st_["t0"]
call("ready", {"round": 1}, c=cc_)
check("« ready » une seule fois par manche (impossible de remettre le chrono à zéro)", st_["t0"] == t1)
st_["t0"] = time.time() - 30
r, _ = call("guess", {"country": "FR"}, c=cc_)
check("bon pays après 30 s : bonus de rapidité partiel, durée donnée", r["ok"] and 0 < r["speed_pts"] < 500 and 29 < r["seconds"] < 32
      and r["points"] == 2000 + 500 + 2000 + r["speed_pts"])

print("accueil : la manche 1 est préparée avant « Commencer »")
api._last_start.clear(); api._last_prep.clear()
cp = make_ctx("q1")
n0 = len([u for u in calls if "Special:FilePath" in u])
r, st = call("prepare", c=cp)
check("prepare accepté", st == 200 and r["ok"])
sq = api._sessions["q1"]
check("manche 1 tirée en arrière-plan", sq["state"] == "new" and sq["pre"]["done"].wait(5) and "r" in sq["pre"])
pre_c = sq["pre"]["r"]["country"]
r, st = call("prepare", c=cp)
check("deuxième prepare : rien de plus à faire (pas de nouveau tirage)", r["ok"] and api._sessions["q1"] is sq)
r, st = call("start", c=cp)
check("start : utilise la manche préparée (même pays, même session)", st == 200 and r["round"] == 1 and api._sessions["q1"] is sq and sq["cur"]["country"] == pre_c)
r, st = call("prepare", c=cp)
check("prepare pendant une partie : n'écrase rien", r["ok"] and api._sessions["q1"] is sq and sq["state"] == "guessing")
api._last_start.clear()
call("start", c=make_ctx("q2"))
check("start sans prepare : marche aussi", api._sessions["q2"]["state"] == "guessing")
api._warm_set.clear()
api._warm_set.update(c for c in codes[:15])
picks = {api._pick_country(api._world, set())["c"] for _ in range(60)}
check("pays déjà prêts préférés quand il y en a assez", picks <= set(codes[:15]))
api._warm_set.clear()
check("sans pays prêts : tous les pays restent possibles", len({api._pick_country(api._world, set())["c"] for _ in range(300)}) > 15)

print("préchargement")
api._last_start.clear()
c3 = make_ctx("p1")
call("start", c=c3)
sp = api._sessions["p1"]
check("préparée en arrière-plan", sp["pre"]["done"].wait(5) and "r" in sp["pre"])
pre_country = sp["pre"]["r"]["country"]
call("guess", {"country": "FR"}, c=c3)
r, st = call("next", c=c3)
check("la manche préparée est bien celle qui est servie", st == 200 and sp["cur"]["country"] == pre_country)
api._last_start.clear()
call("start", c=make_ctx("p2"))
old = api._sessions["p2"]
api._last_start.clear()
call("start", c=make_ctx("p2"))
check("nouvelle partie : l'ancienne est marquée morte (sa préparation sera jetée)", old.get("dead") is True and api._sessions["p2"] is not old)

print("réserve d'images prêtes")
api._stock.clear()
for _ in range(3):
    api._fill_once(ctx, api._world)
check("3 manches en réserve, pays tous différents", len(api._stock) == 3 and len({r["country"] for r in api._stock}) == 3 and all(r["data"][:3] == b"\xff\xd8\xff" for r in api._stock))
stock_c = {r["country"] for r in api._stock}
api._last_start.clear()
n_img = len([u for u in calls if "Special:FilePath" in u])
call("start", c=make_ctx("r1"))
sr = api._sessions["r1"]
check("start : la manche vient de la réserve, sans téléchargement", sr["cur"]["country"] in stock_c and len(api._stock) <= 2)
sr["pre"]["done"].wait(5)
check("la manche suivante a, elle aussi, pris dans la réserve", sr["pre"].get("r", {}).get("country") in stock_c - {sr["cur"]["country"]})
api._stock.clear()
api._fill_once(ctx, api._world)
only = api._stock[0]
check("la réserve respecte « pas deux fois le même pays dans une partie »", api._draw_round(ctx, api._world, {only["country"]}, set())["country"] != only["country"] and len(api._stock) == 1)

print("préparation des listes en arrière-plan")
shutil_pools = os.path.join(ctx.data_dir, "pools")
import shutil  # noqa: E402
shutil.rmtree(shutil_pools, ignore_errors=True)
api._pools.clear()
api.WARM_EVERY = 0
api._warm(ctx, api._world)
files = os.listdir(shutil_pools)
check("une liste par pays préparée sur le disque", len(files) == 24)
check("liste versionnée, avec coordonnées", json.load(open(os.path.join(shutil_pools, files[0])))["v"] == 2 and "lon" in json.load(open(os.path.join(shutil_pools, files[0])))["items"][0])
check("ancienne liste (v1) refaite", (open(os.path.join(shutil_pools, "m_FR.json"), "w").write('{"v":1,"built":%d,"items":[]}' % time.time()) or True) and api._pool_fresh(ctx, "FR") is None)

print("parties périmées (bug « KeyError: tokens »)")
api._last_start.clear(); api._last_prep.clear()
cz = make_ctx("k1")
call("start", c=cz)
old = api._sessions["k1"]
call("guess", {"country": "FR"}, c=cz)                  # partie en cours, manche révélée : l'onglet « périmé » pourrait cliquer « Manche suivante »
api._last_start.clear()
saved_stock, saved_http = list(api._stock), api._http
api._stock.clear(); api._pools.clear(); api._dead.clear()
api._http = lambda *a, **k: (_ for _ in ()).throw(api.GeoError("net", 502))
shutil.rmtree(os.path.join(ctx.data_dir, "pools"), ignore_errors=True)
r, st = call("start", c=cz)
check("nouvelle partie qui échoue (réseau) : erreur propre", st == 502)
check("l'ancienne partie n'est plus branchée", "k1" not in api._sessions and old["dead"] and old["tokens"] == [])
r, st = call("next", c=cz)
check("« Manche suivante » d'un onglet périmé : 409 propre, pas d'exception", st == 409 and r["error"] == "no_game")
api._drop_images(old); api._drop_images(old)
check("_drop_images répétable", old["tokens"] == [])
sd = {"results": [], "total": 0, "used_c": set(), "used_k": set(), "seen": time.time(), "state": "new", "cur": None}
api._activate(ctx, sd, {"data": JPEG, "mime": "image/jpeg", "country": "FR", "key": "x"})
check("_activate tolère une partie sans liste de jetons", len(sd["tokens"]) == 1)
api._http = saved_http
api._stock.extend(saved_stock)
api._pools.clear(); api._dead.clear()

print("robustesse")
api._http = lambda *a, **k: (_ for _ in ()).throw(api.GeoError("net", 502))
api._pools.clear(); api._dead.clear(); api._warmer["on"] = False; api._stock.clear(); api._warm_set.clear()
shutil_dir = os.path.join(ctx.data_dir, "pools")
import shutil  # noqa: E402
shutil.rmtree(shutil_dir, ignore_errors=True)
api._last_start.clear()
r, st = call("start", c=make_ctx("z1"))
check("réseau en panne : erreur propre (502), pas d'exception", st == 502 and r["error"] in ("net", "no_place"))
check("action inconnue : 404", call("nope")[1] in (404, 409))
check("corps invalide toléré", api.handle(ctx, "world", None)[0] is not None if isinstance(api.handle(ctx, "world", None), tuple) else True)

print()
print("ÉCHECS :" if fails else "Tout est bon.", *fails)
sys.exit(1 if fails else 0)
