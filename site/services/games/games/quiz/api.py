# coding: utf-8
"""Quiz de culture générale : partie serveur (la bonne réponse reste ICI jusqu'à ce que le joueur ait répondu).

Une partie = N questions (5, 10, 15 ou 20) à quatre choix. Le joueur choisit avant de commencer : la catégorie, la difficulté et un chrono
par question (ou pas de chrono). Le serveur :
  1. garde en RAM une réserve de 50 questions par couple (catégorie, difficulté), tirée d'Open Trivia DB (gratuit, sans clé, CC BY-SA 4.0) ;
     l'API limite à 1 requête / 5 s par adresse IP : les requêtes sont donc espacées, et la réserve évite d'y retourner à chaque partie ;
  2. tire N questions au hasard (en évitant celles déjà vues par ce joueur), mélange les quatre choix et NE ENVOIE JAMAIS la bonne réponse ;
  3. dans une autre langue que l'anglais, traduit les questions et les réponses avec une CHAÎNE de traducteurs gratuits, essayés dans l'ordre : Lingva (serveurs publics de bénévoles),
     puis MyMemory, puis Argos Translate (bibliothèque locale, hors ligne, sans quota). Un traducteur qui échoue est mis de côté 2 min (15 min si son quota est
     atteint) : les textes suivants passent directement au suivant. Chaque texte traduit est gardé sur disque (data/games/quiz/tr_<langue>.json) : une question déjà
     traduite ne coûte plus rien. Si toute la chaîne échoue, la question est servie en anglais plutôt que de bloquer la partie ;
  4. reçoit la réponse, calcule les points et révèle la bonne réponse. Le client n'envoie jamais de score : le total est calculé ici
     et enregistré par ctx.submit_score() à la fin de la partie.

Points d'une question : difficulté (facile 100, moyenne 150, difficile 200) + bonus de rapidité (jusqu'à +50 %, seulement avec un chrono :
plein si on répond tout de suite, nul à la dernière seconde). Le chrono démarre quand la question est AFFICHÉE chez le joueur (action « ready »,
acceptée une fois par question et au plus 3 s après l'envoi) ; le serveur reste seul juge du temps, avec 1,5 s de tolérance pour le réseau.

Réseau (sortant seulement) : opentdb.com, les serveurs Lingva, api.mymemory.translated.net, et un éventuel serveur LibreTranslate.
Réglages facultatifs (variable d'environnement ou site/.env, relus à chaque appel) :
  QUIZ_TR_CHAIN      ordre des traducteurs, parmi lingva, mymemory, libre, argos (défaut « lingva,mymemory,argos ») ; « argos » seul = tout en local
  QUIZ_LINGVA_URLS   serveurs Lingva à utiliser, séparés par des virgules (défaut : la liste publique, dans le code)
  QUIZ_MAIL          adresse e-mail glissée dans le User-Agent ET envoyée à MyMemory (paramètre « de ») : leur quota gratuit passe de 5 000 à 50 000 caractères par jour
  QUIZ_LIBRE_URL     serveur LibreTranslate (traducteur « libre », à ajouter dans la chaîne) ; QUIZ_LIBRE_KEY : sa clé, s'il en demande une
  QUIZ_ARGOS_AUTO    0 = ne pas télécharger tout seul le modèle d'Argos Translate (pip install argostranslate reste à faire à la main)

Actions (POST /api/g/quiz/<action>) : config, start, ready, answer, next.   Tout est détaillé dans README.md du service games."""
import concurrent.futures
import hashlib
import html
import json
import logging
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque

log = logging.getLogger("games.quiz")
HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))

OPENTDB = "https://opentdb.com/api.php"
MYMEMORY = "https://api.mymemory.translated.net/get"

# (id Open Trivia DB, nom anglais exact renvoyé par l'API) ; le nom affiché est dans lang/ (games.json, s.quiz.cats.c<id>)
CATS = [
    (9, "General Knowledge"), (10, "Entertainment: Books"),
    (11, "Entertainment: Film"), (12, "Entertainment: Music"),
    (13, "Entertainment: Musicals & Theatres"),
    (14, "Entertainment: Television"), (15, "Entertainment: Video Games"),
    (16, "Entertainment: Board Games"), (17, "Science & Nature"),
    (18, "Science: Computers"), (19, "Science: Mathematics"),
    (20, "Mythology"), (21, "Sports"), (22, "Geography"), (23, "History"),
    (24, "Politics"), (25, "Art"), (26, "Celebrities"), (27, "Animals"),
    (28, "Vehicles"), (29, "Entertainment: Comics"),
    (30, "Science: Gadgets"), (31, "Entertainment: Japanese Anime & Manga"),
    (32, "Entertainment: Cartoon & Animations"),
]
CAT_IDS = {c[0] for c in CATS}
CAT_BY_EN = {en: _id for _id, en in CATS}      # les noms français ne sont plus ici : ils sont dans lang/ (games.json, s.quiz.cats)
DIFFS = ("any", "easy", "medium", "hard")
COUNTS = (5, 10, 15, 20)
TIMERS = (0, 10, 20, 30)
BASE_PTS = {"easy": 100, "medium": 150, "hard": 200}
SPEED_SHARE = 0.5                                  # bonus de rapidité maximal, en part des points de base
GRACE_S, READY_MAX_S = 1.5, 3                      # tolérance réseau sur le chrono ; délai maximal entre l'envoi et l'affichage
MAX_SCORE = max(COUNTS) * int(BASE_PTS["hard"] * (1 + SPEED_SHARE))     # borne technique du score enregistré (jamais affichée)

API_GAP = 5.5                                      # secondes entre deux requêtes à Open Trivia DB (leur règle : 1 requête / 5 s / IP)
POOL_SIZES = (50, 15, 5)                           # une catégorie peu fournie refuse un gros lot (code 1) : on réessaie plus petit
POOL_TTL, MAX_POOLS = 12 * 3600, 40
START_EVERY, IDLE_S, SEEN_MAX = 3, 30 * 60, 150
TR_WORKERS, TR_BUDGET_S, TR_MAX_CHARS, TR_CACHE_MAX = 6, 25, 450, 20000
CHAIN_DEFAULT = ("lingva", "mymemory", "argos")    # d'abord les bénévoles (Lingva), puis MyMemory, puis la bibliothèque locale (Argos Translate)
LINGVA_TRIES = 3                                   # serveurs Lingva essayés pour un même texte
LINGVA_DEFAULT = ("https://lingva.ml", "https://translate.plausibility.cloud", "https://lingva.lunar.icu", "https://translate.igna.wtf",
                  "https://translate.projectsegfau.lt", "https://translate.dr460nf1r3.org", "https://lingva.garudalinux.org", "https://translate.jae.fi")
COOLDOWN_S = {"tr_quota": 15 * 60, "tr_unavail": 60}     # temps pendant lequel un traducteur en échec est laissé de côté
COOLDOWN_DEFAULT_S = 120


class QuizError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


_lock = threading.RLock()
_fetch_lock = threading.Lock()
_pools = {}                                        # (catégorie, difficulté) -> {"at", "qs"}
_sessions = {}                                     # id du joueur -> partie en cours
_seen = {}                                         # id du joueur -> questions récemment vues
_last_start = {}
_last_api = 0.0
_tr_lock = threading.Lock()
_tr = {"cache": {}, "dirty": set()}                # par langue : {langue: {empreinte du texte anglais: traduction}} et les langues à réécrire sur disque
_cool = {}                                         # traducteur (ou « lingva:<serveur> ») -> heure où on le réessaie
_argos = {"tr": {}, "installing": set(), "retry_at": {}, "lock": threading.Lock()}      # par langue cible


# ── Réseau (une seule porte : les tests la remplacent) ───────────────────────
def _http(url, timeout=20, max_bytes=2_000_000, data=None, headers=None):
    contact = _env("QUIZ_MAIL") or "https://github.com/zevyk/zevyk-website"
    req = urllib.request.Request(url, data=data, headers={"User-Agent": f"ZevykHome/1.0 ({contact}; projet perso)", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(max_bytes + 1)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise QuizError("net", 502) from e
    if len(raw) > max_bytes:
        raise QuizError("net", 502)
    return raw


def _env(name):
    """Valeur d'un réglage : variable d'environnement, sinon site/.env (relu à chaque appel : pas de redémarrage)."""
    val = os.environ.get(name)
    if val:
        return val.strip()
    for path in (os.environ.get("HOME_ENV_FILE"), os.path.join(SITE, ".env")):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    k, sep, v = line.strip().partition("=")
                    if sep and k.strip() == name and not line.lstrip().startswith("#"):
                        return v.strip().strip("'\"")
        except (OSError, TypeError):
            continue
    return ""


# ── Open Trivia DB ───────────────────────────────────────────────────────────
def _clean(results):
    out = []
    for r in results or []:
        try:
            q = urllib.parse.unquote(r["question"]).strip()
            right = urllib.parse.unquote(r["correct_answer"]).strip()
            wrong = [urllib.parse.unquote(w).strip() for w in r["incorrect_answers"]]
            diff, cat = str(r.get("difficulty", "medium")), urllib.parse.unquote(str(r.get("category", "")))
        except (KeyError, TypeError, AttributeError):
            continue
        choices = [right] + wrong
        if not q or len(choices) != 4 or len({c.lower() for c in choices}) != 4 or not all(choices):
            continue                                                     # on ne garde que de vrais QCM à quatre choix distincts
        out.append({"id": hashlib.sha1(q.encode()).hexdigest()[:12], "q": q, "right": right, "wrong": wrong,
                    "diff": diff if diff in BASE_PTS else "medium", "cat": cat})
    return out


def _opentdb(amount, cat, diff):
    """Un lot de questions (liste vide si Open Trivia DB n'en a pas assez pour ce choix). Espacé de 5,5 s : leur limite est de 1 requête / 5 s."""
    global _last_api
    params = {"amount": amount, "type": "multiple", "encode": "url3986"}
    if cat:
        params["category"] = cat
    if diff != "any":
        params["difficulty"] = diff
    url = OPENTDB + "?" + urllib.parse.urlencode(params)
    with _fetch_lock:
        for _ in range(3):
            wait = API_GAP - (time.time() - _last_api)
            if wait > 0:
                time.sleep(wait)
            try:
                raw = _http(url)
            finally:
                _last_api = time.time()
            try:
                j = json.loads(raw)
                code = j.get("response_code")
            except (ValueError, AttributeError):
                raise QuizError("net", 502)
            if code == 0:
                return _clean(j.get("results"))
            if code != 5:                                                # 1 = pas assez de questions, 2 = paramètre refusé
                return []
    raise QuizError("busy", 429)                                         # 3 fois « trop de requêtes » : on laisse souffler


def _pool(cat, diff):
    key, now = (cat, diff), time.time()
    with _lock:
        cur = _pools.get(key)
    if cur and now - cur["at"] < POOL_TTL:
        return cur["qs"]
    qs = []
    try:
        for amount in POOL_SIZES:
            qs = _opentdb(amount, cat, diff)
            if qs:
                break
    except QuizError:
        if cur:
            return cur["qs"]                                             # panne passagère : la réserve périmée vaut mieux que rien
        raise
    if not qs:
        if cur:
            return cur["qs"]
        raise QuizError("no_questions", 503)
    with _lock:
        _pools[key] = {"at": time.time(), "qs": qs}
        while len(_pools) > MAX_POOLS:
            _pools.pop(min(_pools, key=lambda k: _pools[k]["at"]))
    return qs


def _draw(uid, pool, n):
    with _lock:
        seen = _seen.setdefault(uid, deque(maxlen=SEEN_MAX))
        fresh = [q for q in pool if q["id"] not in seen]
        pick = random.sample(fresh, min(n, len(fresh)))
        if len(pick) < n:
            ids = {q["id"] for q in pick}
            rest = [q for q in pool if q["id"] not in ids]
            pick += random.sample(rest, min(n - len(pick), len(rest)))
        seen.extend(q["id"] for q in pick)
    return pick


# ── Traduction (anglais -> français) ─────────────────────────────────────────
def _key(text):
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def _worth(text):
    return bool(re.search(r"[A-Za-z]{3,}", text)) and len(text) <= TR_MAX_CHARS     # un nombre, une année... ne se traduisent pas


def _cache_path(ctx):
    return os.path.join(ctx.data_dir, "tr_%s.json" % ctx.lang)


def _cache(ctx):
    if ctx.lang not in _tr["cache"]:
        try:
            with open(_cache_path(ctx), encoding="utf-8") as f:
                data = json.load(f)
            _tr["cache"][ctx.lang] = data["t"] if isinstance(data, dict) and isinstance(data.get("t"), dict) else {}
        except (OSError, ValueError, KeyError):
            _tr["cache"][ctx.lang] = {}
    return _tr["cache"][ctx.lang]


def _save_cache(ctx):
    cache = _tr["cache"].get(ctx.lang)
    if not cache or ctx.lang not in _tr["dirty"]:
        return
    while len(cache) > TR_CACHE_MAX:
        cache.pop(next(iter(cache)))                                      # les plus anciennes d'abord
    try:
        os.makedirs(ctx.data_dir, exist_ok=True)
        tmp = _cache_path(ctx) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": 1, "t": cache}, f, ensure_ascii=False)
        os.replace(tmp, _cache_path(ctx))
        _tr["dirty"].discard(ctx.lang)
    except OSError:
        log.exception("écriture du cache de traduction")


def _mymemory(text, lang):
    params = {"q": text, "langpair": "en|" + lang}
    mail = _env("QUIZ_MAIL")
    if "@" in mail:
        params["de"] = mail
    raw = _http(MYMEMORY + "?" + urllib.parse.urlencode(params), timeout=12, max_bytes=200_000)
    try:
        j = json.loads(raw)
        out = (j.get("responseData") or {}).get("translatedText")
        status = str(j.get("responseStatus"))
    except (ValueError, AttributeError):
        raise QuizError("tr", 502)
    if j.get("quotaFinished") or status == "429" or (isinstance(out, str) and "MYMEMORY WARNING" in out.upper()):
        raise QuizError("tr_quota", 503)
    if status != "200" or not isinstance(out, str) or not out.strip():
        raise QuizError("tr", 502)
    return html.unescape(out).strip()


def _libre(text, lang):
    base = _env("QUIZ_LIBRE_URL")
    if not base:
        raise QuizError("tr_unavail", 503)
    body = {"q": text, "source": "en", "target": lang, "format": "text"}
    if _env("QUIZ_LIBRE_KEY"):
        body["api_key"] = _env("QUIZ_LIBRE_KEY")
    raw = _http(base.rstrip("/") + "/translate", timeout=15, max_bytes=200_000, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        out = json.loads(raw).get("translatedText")
    except (ValueError, AttributeError):
        raise QuizError("tr", 502)
    if not isinstance(out, str) or not out.strip():
        raise QuizError("tr", 502)
    return html.unescape(out).strip()


def _lingva(text, lang):
    """Lingva : des serveurs publics tenus par des bénévoles (ils relaient Google Translate). Un serveur en panne est laissé tranquille 2 min ;
    on les prend dans le désordre pour ne pas faire payer toujours le même bénévole."""
    listed = _env("QUIZ_LINGVA_URLS")
    bases = [b.strip().rstrip("/") for b in listed.split(",")] if listed else list(LINGVA_DEFAULT)
    usable = [b for b in bases if b.startswith(("https://", "http://")) and not _cooling("lingva:" + b)]
    if not usable:
        raise QuizError("tr_unavail", 503)
    random.shuffle(usable)
    for base in usable[:LINGVA_TRIES]:
        try:
            raw = _http(base + "/api/v1/en/" + lang + "/" + urllib.parse.quote(text, safe=""), timeout=7, max_bytes=100_000)
            out = json.loads(raw).get("translation")
            if not isinstance(out, str) or not out.strip():
                raise QuizError("tr", 502)                                     # {"error": ...} ou réponse vide
            return html.unescape(out).strip()
        except (QuizError, ValueError, AttributeError) as e:
            _cool_down("lingva:" + base, getattr(e, "code", "tr"))
    raise QuizError("tr", 502)


def _argos_engine(lang):
    """La traduction locale (Argos Translate, hors ligne), ou None : bibliothèque absente, ou modèle anglais -> langue cible pas encore installé
    (il se télécharge alors tout seul en arrière-plan, une fois, ~100 Mo ; QUIZ_ARGOS_AUTO=0 l'interdit). Argos n'a pas toutes les langues."""
    if _argos["tr"].get(lang) is not None:
        return _argos["tr"][lang]
    try:
        import argostranslate.translate as at
    except ImportError:
        return None
    try:
        langs = at.get_installed_languages()
        en, dst = next((x for x in langs if x.code == "en"), None), next((x for x in langs if x.code == lang), None)
        found = en.get_translation(dst) if en and dst else None
    except Exception:                                                      # noqa: BLE001
        log.exception("Argos Translate")
        return None
    if found is None:
        _argos_install(lang)
        return None
    _argos["tr"][lang] = found
    return found


def _argos_install(lang):
    with _lock:
        if lang in _argos["installing"] or time.time() < _argos["retry_at"].get(lang, 0) or _env("QUIZ_ARGOS_AUTO") == "0":
            return
        _argos["installing"].add(lang)
    threading.Thread(target=_argos_install_run, args=(lang,), daemon=True, name="quiz-argos").start()


def _argos_install_run(lang):
    try:
        import argostranslate.package as ap
        ap.update_package_index()
        pkg = next(p for p in ap.get_available_packages() if p.from_code == "en" and p.to_code == lang)
        ap.install_from_path(pkg.download())
        log.info("Argos Translate : modèle anglais -> %s installé", lang)
    except Exception:                                                      # noqa: BLE001
        log.exception("installation du modèle Argos Translate (nouvel essai dans 30 min)")
        _argos["retry_at"][lang] = time.time() + 1800
    finally:
        _argos["installing"].discard(lang)


def _argos_translate(text, lang):
    engine = _argos_engine(lang)
    if engine is None:
        raise QuizError("tr_unavail", 503)
    try:
        with _argos["lock"]:                                               # un seul calcul à la fois : le Pi n'a pas de mémoire à gaspiller
            out = engine.translate(text)
    except Exception:                                                      # noqa: BLE001
        log.exception("Argos Translate")
        raise QuizError("tr", 502)
    if not isinstance(out, str) or not out.strip():
        raise QuizError("tr", 502)
    return out.strip()


PROVIDERS = {"lingva": _lingva, "mymemory": _mymemory, "libre": _libre, "argos": _argos_translate}


def _cooling(key):
    return time.time() < _cool.get(key, 0)


def _cool_down(key, code):
    first = not _cooling(key)                                              # six textes en parallèle échouent ensemble : un seul message
    _cool[key] = time.time() + COOLDOWN_S.get(code, COOLDOWN_DEFAULT_S)
    if code == "tr_quota" and first:
        log.warning("traducteur « %s » : quota atteint, on passe au suivant pendant %d min", key, COOLDOWN_S["tr_quota"] // 60)


def _chain():
    """L'ordre des traducteurs : QUIZ_TR_CHAIN (ex. « lingva,mymemory,argos »), sinon celui par défaut. Les noms inconnus sont ignorés."""
    listed = _env("QUIZ_TR_CHAIN")
    names = [n.strip().lower() for n in listed.split(",")] if listed else list(CHAIN_DEFAULT)
    return [n for n in dict.fromkeys(names) if n in PROVIDERS] or list(CHAIN_DEFAULT)


def _translate_one(text, lang):
    """(traduction, nom du traducteur) : chaque traducteur de la chaîne est essayé à son tour ; celui qui vient d'échouer est mis de côté un moment
    (2 min, 15 min si son quota est atteint) pour que les textes suivants passent directement au suivant, sans attendre un délai d'attente de plus."""
    for name in _chain():
        if _cooling(name):
            continue
        try:
            return PROVIDERS[name](text, lang), name
        except QuizError as e:
            _cool_down(name, e.code)
        except Exception:                                                  # noqa: BLE001
            log.exception("traducteur « %s »", name)
            _cool_down(name, "tr")
    raise QuizError("tr", 502)


def _translate_texts(ctx, texts):
    """{texte anglais: texte français} pour les textes qui ont pu l'être : le cache d'abord, puis la chaîne de traducteurs (6 textes en parallèle)."""
    out, todo = {}, []
    with _tr_lock:
        cache = _cache(ctx)
        for t in dict.fromkeys(texts):
            if not _worth(t):
                out[t] = t
            elif cache.get(_key(t)):
                out[t] = cache[_key(t)]
            else:
                todo.append(t)
    if not todo:
        return out
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=TR_WORKERS)
    futs = {ex.submit(_translate_one, t, ctx.lang): t for t in todo}
    done, _pending = concurrent.futures.wait(futs, timeout=TR_BUDGET_S)
    ex.shutdown(wait=False, cancel_futures=True)
    used = {}
    with _tr_lock:
        for f in done:
            try:
                fr, name = f.result()
            except QuizError:
                continue                                                     # tous les traducteurs ont échoué : ce texte restera en anglais
            except Exception:                                                # noqa: BLE001
                log.exception("traduction")
                continue
            out[futs[f]] = fr
            _cache(ctx)[_key(futs[f])] = fr
            used[name] = used.get(name, 0) + 1
        if used:
            _tr["dirty"].add(ctx.lang)
            log.info("traduction : %s", ", ".join(f"{n} {k}" for n, k in used.items()))
        _save_cache(ctx)
    return out


def _localise(ctx, picked):
    """Les questions tirées, dans la langue du joueur si possible : [{q, choices (la bonne en premier), en (True = servie en anglais)}]."""
    foreign = ctx.lang != "en"
    tr = _translate_texts(ctx, [t for q in picked for t in [q["q"], q["right"], *q["wrong"]]]) if foreign else {}
    out = []
    for q in picked:
        texts = [q["q"], q["right"], *q["wrong"]]
        if foreign and all(t in tr for t in texts) and len({tr[t].lower() for t in texts[1:]}) == 4:
            texts, en = [tr[t] for t in texts], False
        else:
            en = foreign                                                      # traduction demandée mais pas obtenue : on le signale au joueur
        out.append({"q": texts[0], "right": texts[1], "wrong": texts[2:], "en": en, "diff": q["diff"], "cat": q["cat"]})
    return out


# ── Partie ───────────────────────────────────────────────────────────────────
def _sweep():
    now = time.time()
    for uid in [u for u, s in _sessions.items() if now - s["seen"] > IDLE_S]:
        _sessions.pop(uid, None)
    if len(_seen) > 1000:
        _seen.clear()
    for uid in [u for u, t in _last_start.items() if now - t > 600]:
        _last_start.pop(uid, None)


def _cat_name(ctx, en):
    """Nom de la catégorie dans la langue du joueur (ctx.t lit lang/<langue>/games.json, « s.quiz.cats.c<id> »), sinon le nom anglais de l'API."""
    cid, look = CAT_BY_EN.get(en), getattr(ctx, "t", None)
    return (look("games.s.quiz.cats.c%d" % cid) if look and cid else None) or en


def _ask(ctx, sess):
    """La question en cours, telle que le navigateur la reçoit (jamais la bonne réponse). Mélangée une seule fois : un « Réessayer » rend la même."""
    cur = sess["qs"][sess["i"]]
    if "choices" not in cur:
        choices = [cur["right"]] + cur["wrong"]
        random.shuffle(choices)
        cur["choices"], cur["answer"] = choices, choices.index(cur["right"])
    sess["state"], sess["ready"], sess["t0"] = "asking", False, time.time()
    sess["payload"] = {"n": sess["i"] + 1, "of": len(sess["qs"]), "q": cur["q"], "choices": cur["choices"], "diff": cur["diff"], "en": cur["en"],
                       "cat": _cat_name(ctx, cur["cat"]), "timer": sess["timer"], "score": sess["score"]}
    return sess["payload"]


def _points(diff, ok, seconds, timer):
    if not ok:
        return 0, 0
    base = BASE_PTS.get(diff, BASE_PTS["medium"])
    speed = int(round(base * SPEED_SHARE * max(0.0, 1 - seconds / timer))) if timer else 0
    return base + speed, speed


def _int(v, allowed, default):
    return v if isinstance(v, int) and not isinstance(v, bool) and v in allowed else default


def handle(ctx, action, data):
    try:
        return _handle(ctx, action, data if isinstance(data, dict) else {})
    except QuizError as e:
        return {"error": e.code}, e.status


def _handle(ctx, action, data):
    uid = ctx.user.id
    if action not in ("config", "start", "ready", "answer", "next"):
        raise QuizError("not_found", 404)
    if action == "config":
        return {"categories": [{"id": c[0], "name": _cat_name(ctx, c[1])} for c in CATS], "counts": list(COUNTS), "timers": list(TIMERS), "difficulties": list(DIFFS),
                "translated": ctx.lang != "en"}
    with _lock:
        _sweep()
    now = time.time()
    if action == "start":
        if now - _last_start.get(uid, 0) < START_EVERY:
            raise QuizError("busy", 429)
        _last_start[uid] = now
        cat = _int(data.get("category"), CAT_IDS | {0}, None)
        diff = data.get("difficulty") if data.get("difficulty") in DIFFS else None
        count, timer = _int(data.get("count"), COUNTS, None), _int(data.get("timer"), TIMERS, None)
        if cat is None or diff is None or count is None or timer is None:
            raise QuizError("bad_request", 400)
        _sessions.pop(uid, None)                                              # une nouvelle partie remplace l'ancienne, même si le tirage échoue
        picked = _draw(uid, _pool(cat, diff), count)
        sess = {"qs": _localise(ctx, picked), "i": 0, "score": 0, "ok": 0, "timer": timer, "state": "new", "seen": now, "results": [], "last": None, "final": None}
        with _lock:
            _sessions[uid] = sess
        return _ask(ctx, sess)
    sess = _sessions.get(uid)
    if not sess:
        raise QuizError("bad_request", 400)
    sess["seen"] = now
    n = data.get("n")
    if action == "ready":                                                     # la question est affichée : le chrono démarre maintenant (au plus 3 s après l'envoi)
        if sess["state"] == "asking" and not sess["ready"] and n == sess["i"] + 1:
            sess["t0"], sess["ready"] = min(now, sess["t0"] + READY_MAX_S), True
        return {"ok": True}
    if action == "answer":
        if n != sess["i"] + 1:
            raise QuizError("bad_request", 400)
        if sess["state"] == "revealed":
            return sess["last"]                                               # le « Réessayer » d'un réseau coupé : même réponse, rien n'est compté deux fois
        if sess["state"] != "asking":
            raise QuizError("bad_request", 400)
        choice = data.get("choice")
        cur = sess["qs"][sess["i"]]
        seconds = max(0.0, now - sess["t0"])
        late = bool(sess["timer"]) and seconds > sess["timer"] + GRACE_S                  # répondu après la fin du chrono (plus la tolérance)
        picked = choice if isinstance(choice, int) and not isinstance(choice, bool) and 0 <= choice < 4 else None      # None = « Passer » ou temps écoulé
        timeout = late or (picked is None and bool(sess["timer"]) and data.get("timeout") is True)                     # le client signale que son chrono est arrivé à zéro
        ok = picked is not None and not late and picked == cur["answer"]
        pts, speed = _points(cur["diff"], ok, min(seconds, sess["timer"] or 0), sess["timer"])
        sess["score"] += pts
        sess["ok"] += 1 if ok else 0
        sess["results"].append({"ok": ok, "q": cur["q"], "right": cur["right"], "mine": cur["choices"][picked] if picked is not None else None})
        sess["state"] = "revealed"
        sess["last"] = {"ok": ok, "right": cur["answer"], "points": pts, "speed": speed, "timeout": timeout, "skipped": picked is None and not timeout,
                        "seconds": round(seconds, 1), "score": sess["score"], "n": sess["i"] + 1, "of": len(sess["qs"])}
        return sess["last"]
    if action == "next":
        if sess["state"] == "asking" and n == sess["i"] + 1:
            return sess["payload"]                                            # le « Réessayer » d'un réseau coupé : la même question
        if sess["state"] == "done":
            return sess["final"]
        if sess["state"] != "revealed" or n != sess["i"] + 2:
            raise QuizError("bad_request", 400)
        if sess["i"] + 1 < len(sess["qs"]):
            sess["i"] += 1
            return _ask(ctx, sess)
        best = None
        if sess["score"] > 0:
            try:
                best = ctx.submit_score(sess["score"])
            except Exception:                                                 # noqa: BLE001
                log.exception("enregistrement du score")
        missed = [{"q": r["q"], "right": r["right"], "mine": r["mine"]} for r in sess["results"] if not r["ok"]]
        sess["state"], sess["final"] = "done", {"final": True, "score": sess["score"], "correct": sess["ok"], "total": len(sess["qs"]), "best": best, "missed": missed}
        return sess["final"]
    raise QuizError("not_found", 404)
