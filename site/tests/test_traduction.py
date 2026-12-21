# coding: utf-8
"""Test du service « traduction » : droits, traduction automatique (moteurs simulés), éditeur manuel, validation, drapeaux,
langues. PythonAnywhere et les moteurs de traduction sont simulés. Lancer : python tests/test_traduction.py"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import types
import urllib.error
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
SITE_LANG, PA_LANG, RUN = (os.path.join(tmp, n) for n in ("lang", "pa_lang", "run"))
os.makedirs(RUN)
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "data"),
                  HOME_SERVICES_DIR=os.path.join(tmp, "services"), HOME_LANG_DIR=SITE_LANG, HOME_PA_LANG_DIR=PA_LANG,
                  SITE_PA_DIR=RUN, PA_URL="https://pa.test", PA_SERVER_SECRET="s" * 40, LOCAL_SECRET="l" * 40, DEFAULT_LANG="en")
os.makedirs(os.path.join(tmp, "data", "themes"))
os.makedirs(os.environ["HOME_SERVICES_DIR"])
shutil.copytree(os.path.join(HOME, "services", "traduction"), os.path.join(os.environ["HOME_SERVICES_DIR"], "traduction"),
                ignore=shutil.ignore_patterns("__pycache__"))


def put(base, rel, data):
    path = os.path.join(base, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


shutil.copy(os.path.join(HOME, "lang", "en", "traduction.json"), os.path.join(tmp, "traduction.json"))
for base in (SITE_LANG, PA_LANG):
    put(base, "en/_meta.json", {"name": "English", "status": "live"})
    put(base, "fr/_meta.json", {"name": "Français", "status": "live"})
    put(base, "es/_meta.json", {"name": "Español", "status": "draft"})
    put(base, "de/_meta.json", {"name": "Deutsch", "status": "disabled", "was": "live"})
shutil.copy(os.path.join(tmp, "traduction.json"), os.path.join(SITE_LANG, "en", "traduction.json"))
put(SITE_LANG, "en/accueil.json", {"hello": "Hello, {pseudo}", "nested": {"add": "Add an announcement", "days": "3 days"}, "keep": "Keep me"})
put(SITE_LANG, "en/common.json", {"core": {"menu": "Menu", "language": "Language"}, "roles": {"user": "User", "guest": "Guest", "vip": "VIP",
                                    "moderator": "Moderator", "admin": "Admin", "owner": "Owner", "banned": "Banned"}})
put(PA_LANG, "en/common.json", {"login": {"title": "Log in"}})
put(SITE_LANG, "manual/fr/accueil.json", {"keep": "Garde-moi (à la main)"})
sys.path.insert(0, HOME)

from core import auth, i18n, pa, registry, sessions, web  # noqa: E402

registry.discover()
svc = registry.get("traduction")
assert svc is not None and svc.port == 5140 and svc.access == "user"

PAUSERS = [{"id": 2, "pseudo": "kiwi", "role": "user", "base_role": "user"}, {"id": 3, "pseudo": "lina", "role": "user", "base_role": "user"},
           {"id": 9, "pseudo": "Guest-9", "role": "guest", "base_role": "guest"}]


def fake_pa(method, path, headers, body, timeout):
    m = re.match(r"^/api/admin/users\?(.*)$", path)
    assert m and headers["Authorization"] in ("Bearer orion", "Bearer boss")
    q = urllib.parse.parse_qs(m.group(1)).get("q", [""])[0].lower()
    return 200, {"users": [u for u in PAUSERS if q in u["pseudo"].lower()]}


pa.transport = fake_pa
ACCOUNTS = {"kiwi": (2, "user"), "lina": (3, "user"), "orion": (4, "admin"), "boss": (5, "owner"), "guest": (9, "guest")}
USERS = {sid: auth.User.from_api({"id": i, "pseudo": sid, "role": role, "base_role": role, "is_guest": role == "guest", "lang": "en", "terms_ok": True})
         for sid, (i, role) in ACCOUNTS.items()}
USERS["banni"] = auth.User.from_api({"id": 10, "pseudo": "banni", "role": "banned", "base_role": "user", "banned": True, "terms_ok": True})
sessions.get = lambda sid: types.SimpleNamespace(user=USERS.get(sid), token=sid) if sid in USERS else None
app = web.create_app(svc)


def client(sid):
    c = app.test_client()
    c.environ_base["HTTP_X_SID"] = sid
    c.environ_base["HTTP_X_CSRF_TOKEN"] = web.csrf_token(sid)
    return c


K, L, O, B, G, X = (client(x) for x in ("kiwi", "lina", "orion", "boss", "guest", "banni"))
ok = fail = 0


def check(label, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("ÉCHEC :", label)


def post(c, path, body):
    return c.post(path, data=json.dumps(body), content_type="application/json")


def jget(c, path):
    r = c.get(path)
    return r.status_code, (r.get_json(silent=True) or {})


# ── moteurs simulés ──
from tr_lib import engine, layers, store  # noqa: E402

engine.DELAY = 0
engine.DEAD_FOR = 0              # pas de mise de côté dans les tests de tâche (une panne simulée ne dure qu'une clé)
calls = []
MM = {"mode": ""}                 # "quota" ou "http429" : MyMemory refuse


def fake_transport(url, timeout=12):
    calls.append(url)
    if "/api/v1/" in url:
        if url.startswith("https://down.test/"):
            raise OSError("down")
        _, _, _, _, _, src, dst, text = url.split("/", 7)
        text = urllib.parse.unquote(text)
        if "LINGVA_DOWN" in text:
            raise OSError("down")
        if "MANGLE" in text:
            return json.dumps({"translation": "sans variables"})
        return json.dumps({"translation": f"[{dst}] {text}"})
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    if MM["mode"] == "http429":
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)
    if MM["mode"] == "quota":
        return json.dumps({"responseStatus": 429, "responseDetails": "x", "responseData": {"translatedText":
                           "MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS FOR TODAY. NEXT AVAILABLE IN 02 HOURS 03 MINUTES 04 SECONDS VISIT https://mymemory.translated.net/doc/usagelimits.php TO TRANSLATE MORE"}})
    if "MANGLE" in q["q"][0]:
        return json.dumps({"responseStatus": 200, "responseData": {"translatedText": "sans variables"}})
    return json.dumps({"responseStatus": 200, "responseData": {"translatedText": "{} (mm)".format(q["q"][0])}})


engine.transport = fake_transport


def run_job(c, lang, trees):
    r = post(c, "/api/auto/start", {"lang": lang, "trees": trees})
    assert r.status_code == 200, r.get_data(as_text=True)
    for _ in range(200):
        s = engine.status()
        if not s["running"]:
            return s
        time.sleep(0.02)
    raise AssertionError("la tâche ne finit pas")


# ── accès ──
check("invité : pas d'accès", G.get("/manual").status_code == 403)
check("banni : pas d'accès", X.get("/manual").status_code == 403)
check("membre : éditeur manuel visible", K.get("/manual").status_code == 200)
check("membre : page « mes drapeaux » visible", K.get("/me").status_code == 200)
for p in ("/auto", "/review", "/flags", "/api/overview", "/api/review", "/api/flags"):
    check(f"membre : {p} refusé", K.get(p).status_code == 403)
check("admin : / renvoie vers l'automatique", O.get("/").status_code == 302 and O.get("/").headers["Location"].endswith("/auto"))
check("membre : / renvoie vers le manuel", K.get("/").headers["Location"].endswith("/manual"))
for p in ("/auto", "/manual", "/review", "/flags", "/me"):
    check(f"owner : {p} s'ouvre", B.get(p).status_code == 200)
check("POST sans jeton CSRF refusé", app.test_client().post("/api/auto/cancel", headers={"X-Sid": "orion"}).status_code == 400)
check("service : nom et description en français et en anglais", svc.name("fr") == "Traductions" and svc.name("en") == "Translations" and "automatique" in svc.description("fr"))

# ── aperçu et langues ──
code, d = jget(O, "/api/overview")
langs = {l["code"]: l for l in d["languages"]}
check("aperçu : 4 langues, états lus", set(langs) == {"en", "fr", "es", "de"} and langs["de"]["status"] == "disabled" and langs["es"]["status"] == "draft")
check("aperçu : clés à traduire par dossier (la clé corrigée à la main est sautée)", langs["fr"]["pending"]["pa"] == 1 and langs["fr"]["pending"]["site"] >= 12)
check("aperçu : langue désactivée sans compteur", langs["de"]["pending"] == {} and langs["en"]["pending"] == {})
check("deux dossiers connus", d["trees"] == ["site", "pa"])

# ── traduction automatique ──
check("langue source refusée", post(O, "/api/auto/start", {"lang": "en", "trees": ["site"]}).status_code == 400)
check("langue désactivée refusée", post(O, "/api/auto/start", {"lang": "de", "trees": ["site"]}).status_code == 400)
check("aucun dossier : refusé", post(O, "/api/auto/start", {"lang": "fr", "trees": []}).status_code == 400)
put(SITE_LANG, "en/accueil.json", {"hello": "Hello, {pseudo}", "nested": {"add": "Add an announcement", "days": "3 days LINGVA_DOWN"},
                                    "keep": "Keep me", "bad": "MANGLE {name}"})
s = run_job(O, "fr", ["site", "pa"])
fr = layers.flat("site", "fr", "accueil.json", False)
check("auto : variable protégée", fr["hello"] == "[fr] Hello, {pseudo}")
check("auto : structure imbriquée conservée", json.load(open(os.path.join(SITE_LANG, "fr", "accueil.json")))["nested"]["add"] == "[fr] Add an announcement")
check("auto : Lingva en panne, MyMemory prend le relais", fr["nested.days"].endswith("(mm)") and "{" not in fr["nested.days"])
check("auto : clé corrigée à la main sautée", "keep" not in fr)
check("auto : traduction sans les variables refusée par les deux moteurs", "bad" not in fr and s["failed"] == 1)
check("auto : dossier pa traduit aussi", layers.flat("pa", "fr", "common.json", False).get("login.title") == "[fr] Log in")
check("auto : demande d'envoi à PythonAnywhere déposée", os.path.exists(os.path.join(RUN, "request")) and s["pa_push"] is True)
check("auto : le site relit les langues", i18n.t("accueil.hello", "fr", pseudo="Zo") == "[fr] Hello, Zo")
check("auto : la correction manuelle l'emporte", i18n.t("accueil.keep", "fr") == "Garde-moi (à la main)")
n_before = len(calls)
code, d = jget(O, "/api/overview")
check("auto : seul l'échec reste à faire", {l["code"]: l for l in d["languages"]}["fr"]["pending"] == {"site": 1, "pa": 0})
put(SITE_LANG, "en/accueil.json", {"hello": "Hello, {pseudo}!", "nested": {"add": "Add an announcement", "days": "3 days"}, "keep": "Keep me"})
code, d = jget(O, "/api/overview")
check("auto : seuls les deux textes modifiés sont à refaire (la clé supprimée ne compte plus)", {l["code"]: l for l in d["languages"]}["fr"]["pending"] == {"site": 2, "pa": 0})
run_job(O, "fr", ["site"])
check("auto : clé supprimée de l'anglais retirée de la traduction", "bad" not in layers.flat("site", "fr", "accueil.json", False))
check("auto : texte modifié retraduit", layers.flat("site", "fr", "accueil.json", False)["hello"] == "[fr] Hello, {pseudo}!")
check("auto : brouillon traduisible (es)", run_job(O, "es", ["site"])["done"] >= 3)
check("auto : un membre ne peut pas lancer", post(K, "/api/auto/start", {"lang": "fr", "trees": ["site"]}).status_code == 403)

# ── plusieurs instances Lingva ──
engine.DEAD_FOR = 300
os.environ["LINGVA_URLS"] = "https://down.test, http://pas-https.test, https://lingva.test/"
engine._dead.clear()
calls.clear()
out, eng = engine.translate("Hello {x}", "en", "fr")
check("Lingva : liste du .env (https seulement), 2e instance utilisée", out == "[fr] Hello {x}" and eng == "lingva"
      and engine.lingva_bases() == ["https://down.test", "https://lingva.test"])
check("Lingva : l'instance en panne est mise de côté", engine._dead.get("https://down.test", 0) > time.time())
calls.clear()
engine.translate("Hello again", "en", "fr")
check("Lingva : instance mise de côté non réessayée", not any(c.startswith("https://down.test") for c in calls))
os.environ["LINGVA_URLS"] = "https://down.test"
engine._dead.clear()
out, eng = engine.translate("Hello", "en", "fr")
check("Lingva : toutes en panne -> MyMemory, raison dans le journal", eng.startswith("mymemory (after lingva: down.test: OSError)"))
out, eng = engine.translate("Hello", "en", "fr")
check("Lingva : toutes au repos -> MyMemory sans attendre", "all instances are resting" in eng)
os.environ["LINGVA_URLS"] = "off"
calls.clear()
out, eng = engine.translate("Hello", "en", "fr")
check("Lingva : « off » -> MyMemory seul, aucune requête Lingva", eng.startswith("mymemory (after lingva: off)") and not any("/api/v1/" in c for c in calls))
os.environ["LINGVA_URLS"] = "http://127.0.0.1:3000/, http://exemple.test:3000"
check("Lingva : instance locale en http acceptée, autre http refusée", engine.lingva_bases() == ["http://127.0.0.1:3000"])
os.environ["MYMEMORY_EMAIL"] = "moi@exemple.test"
os.environ["LINGVA_URLS"] = "off"
calls.clear()
engine.translate("Hello", "en", "fr")
check("MyMemory : e-mail envoyé (paramètre « de »)", any("de=moi%40exemple.test" in c for c in calls))
del os.environ["MYMEMORY_EMAIL"]
del os.environ["LINGVA_URLS"]
engine._dead.clear()
engine.DEAD_FOR = 0
check("Lingva : liste par défaut sans .env", engine.lingva_bases()[0] == engine.DEFAULT_LINGVA[0] and len(engine.lingva_bases()) == 7)

# ── MyMemory refuse : on arrête d'insister ──
PAUSE = os.path.join(tmp, "data", "traduction", "mymemory_pause.json")
os.environ["LINGVA_URLS"] = "off"
MM["mode"] = "quota"
calls.clear()
try:
    engine.translate("Hello", "en", "fr")
    check("MyMemory : quota atteint -> arrêt", False)
except engine.Unavailable as e:
    check("MyMemory : quota atteint -> arrêt (aucun moteur)", "daily quota reached" in str(e) and "lingva: off" in str(e))
pause = engine.mymemory_pause()
check("MyMemory : pause = délai donné par MyMemory (~2 h 04)", pause is not None and 7300 < pause[0] - time.time() < 7500 and os.path.exists(PAUSE))
n = len(calls)
try:
    engine.translate("Hello", "en", "fr")
except engine.Unavailable:
    pass
check("MyMemory en pause : plus aucune requête envoyée", len(calls) == n)
put(SITE_LANG, "en/accueil.json", {"hello": "Hello, {pseudo}!", "nested": {"add": "Add an announcement", "days": "3 days"}, "keep": "Keep me", "extra": "Extra text"})
s = run_job(O, "fr", ["site"])
check("tâche : s'arrête quand plus aucun moteur, sans requête", s["stopped"].startswith("lingva: off") and s["done"] == 0 and s["failed"] == 0 and len(calls) == n)
check("tâche : le message d'arrêt est dans le journal", any(l.startswith("stopped") for l in s["log"]))
os.remove(PAUSE)
MM["mode"] = "http429"
try:
    engine.translate("Hello", "en", "fr")
    check("MyMemory : HTTP 429 -> pause", False)
except engine.Unavailable:
    check("MyMemory : HTTP 429 -> pause d'1 h", 3500 < engine.mymemory_pause()[0] - time.time() <= 3600)
os.remove(PAUSE)
MM["mode"] = ""
del os.environ["LINGVA_URLS"]
engine._dead.clear()

# ── dossier non inscriptible (pa/ verrouillé pour le compte « site ») ──
real_access, real_save = os.access, layers.save_flat
os.access = lambda p, m, *a, **k: False if str(p).startswith(PA_LANG) else real_access(p, m, *a, **k)
r = post(O, "/api/auto/start", {"lang": "fr", "trees": ["site", "pa"]})
check("pa/lang non inscriptible : refus avant de dépenser du quota", r.status_code == 409 and r.get_json() == {"error": "not_writable", "key": "pa/lang"}
      and not engine.status()["running"])
check("aperçu : pa signalé en lecture seule", jget(O, "/api/overview")[1]["writable"] == {"site": True, "pa": False})
os.access = real_access


def failing_save(tree, *a, **k):
    if tree == "pa":
        raise PermissionError("denied")
    return real_save(tree, *a, **k)


layers.save_flat = failing_save
put(PA_LANG, "en/common.json", {"login": {"title": "Log in", "extra": "Extra"}})
s = run_job(O, "fr", ["pa"])
check("tâche : écriture impossible -> erreur claire, pas « terminé »", s["error"] == "not_writable" and s["stopped"] == ""
      and any(l.startswith("error") for l in s["log"]))
r = post(O, "/api/editor/save", {"tree": "pa", "file": "common.json", "target": "fr", "items": [{"key": "login.title", "text": "Connexion"}]})
check("éditeur : écriture impossible -> 409 not_writable (pas d'erreur 500)", r.status_code == 409 and r.get_json()["error"] == "not_writable")
layers.save_flat = real_save

# ── éditeur : droits ──
code, d = jget(K, "/api/editor/meta")
check("membre sans drapeau : aucune langue à traduire", d["targets"] == [] and d["staff"] is False)
code, d = jget(O, "/api/editor/meta")
check("admin : langues cibles = toutes sauf en et désactivées", [t["code"] for t in d["targets"]] == ["es", "fr"])
check("sources : en incluse, désactivée exclue", [t["code"] for t in d["sources"]] == ["en", "es", "fr"])
q = "/api/editor?tree=site&file=accueil.json&"
check("membre sans drapeau : refusé", K.get(q + "target=fr&source=en").status_code == 403)

# ── drapeaux ──
future = time.strftime("%Y-%m-%d", time.localtime(time.time() + 20 * 86400))
check("drapeau : membre ne peut pas en donner", post(K, "/api/flags", {"user_id": 3, "pseudo": "lina", "lang": "fr"}).status_code == 403)
check("drapeau : date passée refusée", post(O, "/api/flags", {"user_id": 3, "pseudo": "lina", "lang": "fr", "expires": "2020-01-01"}).get_json()["error"] == "past")
check("drapeau : langue source refusée", post(O, "/api/flags", {"user_id": 3, "pseudo": "lina", "lang": "en"}).get_json()["error"] == "lang")
check("drapeau : pseudo qui ne correspond pas à l'identifiant refusé", post(O, "/api/flags", {"user_id": 3, "pseudo": "kiwi", "lang": "fr"}).status_code == 404)
check("drapeau : invité refusé", post(O, "/api/flags", {"user_id": 9, "pseudo": "Guest", "lang": "fr"}).status_code == 404)
check("drapeau : lina traducteur fr (avec expiration)", post(O, "/api/flags", {"user_id": 3, "pseudo": "lina", "lang": "fr", "expires": future}).status_code == 200)
check("drapeau : kiwi toutes les langues", post(B, "/api/flags", {"user_id": 2, "pseudo": "kiwi", "lang": "*"}).status_code == 200)
code, d = jget(O, "/api/flags")
check("drapeaux actifs listés", code == 200 and len(d["flags"]) == 2 and any(f["lang"] == "*" for f in d["flags"]))
code, d = jget(O, "/api/users?q=li")
check("recherche de membres (sans invités)", [u["pseudo"] for u in d["users"]] == ["lina"])
code, d = jget(L, "/api/editor/meta")
check("lina : seulement fr", [t["code"] for t in d["targets"]] == ["fr"])
code, d = jget(K, "/api/editor/meta")
check("kiwi (toutes) : fr et es", [t["code"] for t in d["targets"]] == ["es", "fr"])
check("lina : espagnol refusé", L.get(q + "target=es&source=en").status_code == 403)
check("même langue source et cible refusée", L.get(q + "target=fr&source=fr").get_json()["error"] == "same_language")
check("source désactivée refusée", L.get(q + "target=fr&source=de").get_json()["error"] == "lang")

# ── éditeur : lecture avec une autre langue source ──
code, d = jget(K, q + "target=es&source=fr")
rows = {r["key"]: r for r in d["rows"]}
check("source française pour traduire l'espagnol", rows["hello"]["source"] == "[fr] Hello, {pseudo}!" and rows["keep"]["source"] == "Garde-moi (à la main)")
check("états : auto / manquant", rows["hello"]["state"] == "auto" and set(r["state"] for r in d["rows"]) <= {"auto", "missing"})
code, d = jget(L, q + "target=fr&source=en&filter=review")
check("filtre « à revoir » : seule une ancienne correction sans empreinte", [r["key"] for r in d["rows"]] == ["keep"])
code, d = jget(L, q + "target=fr&source=en")
rows = {r["key"]: r for r in d["rows"]}
check("source anglaise + état validé pour la correction manuelle", rows["hello"]["source"] == "Hello, {pseudo}!" and rows["keep"]["state"] in ("review", "validated"))

# ── éditeur : propositions et validation ──
body = {"tree": "site", "file": "accueil.json", "target": "fr", "items": [{"key": "hello", "text": "Salut, {pseudo} !"}]}
r = post(L, "/api/editor/save", body)
check("membre : la correction est proposée, pas appliquée", r.get_json() == {"proposed": 1} and "hello" not in layers.flat("site", "fr", "accueil.json", True))
check("la clé passe en attente (texte de la personne)", {r["key"]: r for r in L.get(q + "target=fr&source=en").get_json()["rows"]}["hello"]["state"] == "pending")
check("placeholders modifiés refusés", post(L, "/api/editor/save", {**body, "items": [{"key": "hello", "text": "Salut"}]}).get_json()["error"] == "placeholders")
check("texte vide refusé", post(L, "/api/editor/save", {**body, "items": [{"key": "hello", "text": "  "}]}).get_json()["error"] == "empty")
check("clé inconnue refusée", post(L, "/api/editor/save", {**body, "items": [{"key": "nope", "text": "x"}]}).get_json()["error"] == "key")
check("langue non autorisée refusée", post(L, "/api/editor/save", {**body, "target": "es"}).status_code == 403)
check("dossier inconnu refusé", post(L, "/api/editor/save", {**body, "tree": "x"}).get_json()["error"] == "tree")
post(L, "/api/editor/save", {**body, "items": [{"key": "hello", "text": "Salut, {pseudo} ! (v2)"}]})
code, d = jget(O, "/api/review")
check("validation : une seule proposition par clé et par personne", len(d["proposals"]) == 1 and d["proposals"][0]["text"].endswith("(v2)") and d["proposals"][0]["stale"] is False)
check("validation : membre refusé", K.get("/api/review").status_code == 403 and post(K, "/api/review/1", {"action": "approve"}).status_code == 403)
pid = d["proposals"][0]["id"]
check("badge « à valider » sur l'onglet", "tr-count" in O.get("/auto").get_data(as_text=True))
check("validation : approbation", post(O, f"/api/review/{pid}", {"action": "approve"}).status_code == 200)
check("validation : correction écrite à la main + prise en compte par le site", i18n.t("accueil.hello", "fr", pseudo="Zo") == "Salut, Zo ! (v2)")
check("validation : état « validé » (empreinte de l'anglais)", {r["key"]: r for r in O.get(q + "target=fr&source=en").get_json()["rows"]}["hello"]["state"] == "validated")
check("validation : déjà traitée", post(O, f"/api/review/{pid}", {"action": "approve"}).status_code == 404)
put(SITE_LANG, "en/accueil.json", {"hello": "Hello again, {pseudo}!", "nested": {"add": "Add an announcement", "days": "3 days"}, "keep": "Keep me"})
check("anglais modifié : la correction passe « à revoir »", {r["key"]: r for r in O.get(q + "target=fr&source=en&filter=review").get_json()["rows"]}["hello"]["state"] == "review")
post(L, "/api/editor/save", {**body, "items": [{"key": "nested.days", "text": "3 jours"}]})
check("rejet", post(O, f"/api/review/{jget(O, '/api/review')[1]['proposals'][0]['id']}", {"action": "reject"}).status_code == 200 and jget(O, "/api/review")[1]["proposals"] == [])
post(L, "/api/editor/save", {**body, "items": [{"key": "nested.days", "text": "3 jours"}, {"key": "nested.add", "text": "Ajouter une annonce"}]})
check("tout valider", post(O, "/api/review/all", {}).get_json()["n"] == 2 and i18n.t("accueil.nested.add", "fr") == "Ajouter une annonce")

# ── éditeur : un admin enregistre directement ──
r = post(O, "/api/editor/save", {"tree": "pa", "file": "common.json", "target": "fr", "items": [{"key": "login.title", "text": "Connexion"}]})
check("admin : appliqué tout de suite (dossier pa) + envoi à PythonAnywhere demandé", r.get_json() == {"applied": 1} and layers.flat("pa", "fr", "common.json", True)["login.title"] == "Connexion")
os.remove(os.path.join(RUN, "request"))
post(B, "/api/editor/save", {"tree": "pa", "file": "common.json", "target": "es", "items": [{"key": "login.title", "text": "Entrar"}]})
check("langue brouillon côté pa : dossier avec _meta (pas « live » par défaut)", layers.languages("pa")["es"]["status"] == "draft" and os.path.exists(os.path.join(RUN, "request")))

# ── expiration et révocation ──
with store.tx() as c:
    c.execute("UPDATE flags SET expires = ? WHERE pseudo = 'lina'", (time.time() - 5,))
check("drapeau expiré : plus d'accès", L.get(q + "target=fr&source=en").status_code == 403 and jget(L, "/api/me/flags")[1]["flags"] == [])
post(O, "/api/flags", {"user_id": 3, "pseudo": "lina", "lang": "fr", "expires": future})
mine = jget(L, "/api/me/flags")[1]["flags"]
check("mes drapeaux : lina voit le sien", len(mine) == 1 and mine[0]["lang"] == "fr" and mine[0]["expires"] > time.time())
kiwi_flag = jget(K, "/api/me/flags")[1]["flags"][0]["id"]
check("révoquer le drapeau d'un autre : refusé", post(L, f"/api/flags/{kiwi_flag}/revoke", {}).status_code == 404)
check("révoquer son propre drapeau", post(L, f"/api/flags/{mine[0]['id']}/revoke", {}).status_code == 200 and L.get(q + "target=fr&source=en").status_code == 403)
check("un admin retire le drapeau de kiwi", post(O, f"/api/flags/{kiwi_flag}/revoke", {}).status_code == 200 and jget(K, "/api/editor/meta")[1]["targets"] == [])

# ── langues : créer, activer, désactiver, réactiver ──
check("créer : code invalide", post(O, "/api/lang", {"code": "x", "name": "X"}).status_code == 400)
check("créer : doublon", post(O, "/api/lang", {"code": "fr", "name": "Français"}).status_code == 400)
check("créer : membre refusé", post(K, "/api/lang", {"code": "it", "name": "Italiano"}).status_code == 403)
check("créer en brouillon dans les deux dossiers", post(O, "/api/lang", {"code": "it", "name": "Italiano"}).status_code == 200
      and layers.languages("site")["it"]["status"] == "draft" and layers.languages("pa")["it"]["status"] == "draft" and not i18n.is_valid("it"))
check("activer", post(O, "/api/lang/it/status", {"status": "live"}).status_code == 200 and i18n.is_valid("it"))
check("désactiver : disparaît du site, fichiers conservés", post(O, "/api/lang/fr/status", {"status": "disabled"}).status_code == 200
      and not i18n.is_valid("fr") and os.path.exists(os.path.join(SITE_LANG, "fr", "accueil.json")) and layers.languages("pa")["fr"]["status"] == "disabled")
check("désactivée : plus de cible ni de source", "fr" not in [t["code"] for t in jget(O, "/api/editor/meta")[1]["targets"] + jget(O, "/api/editor/meta")[1]["sources"]])
check("réactiver : retrouve son état d'avant", post(O, "/api/lang/fr/status", {"status": "reactivate"}).status_code == 200 and i18n.is_valid("fr")
      and layers.languages("site")["fr"]["status"] == "live" and "was" not in json.load(open(os.path.join(SITE_LANG, "fr", "_meta.json"))))
check("l'anglais ne se désactive pas", post(O, "/api/lang/en/status", {"status": "disabled"}).status_code == 400 and i18n.is_valid("en"))
check("état inconnu refusé", post(O, "/api/lang/fr/status", {"status": "zzz"}).status_code == 400)

# ── pages : rendu et échappement ──
t = O.get("/flags").get_data(as_text=True)
check("page : pas de script ni de style en ligne, jeton CSRF fourni", "traduction.js" in t and 'style="' not in t.split('<main class="content">')[1] and "data-csrf=" in t)
check("page : textes anglais du service (aucune clé brute)", "traduction." not in O.get("/auto").get_data(as_text=True).split('<main class="content">')[1].replace("traduction.css", "").replace("traduction.js", ""))

print(f"\n{ok} ok, {fail} échec(s)")
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
