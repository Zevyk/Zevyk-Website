# coding: utf-8
"""Traduction automatique : Lingva, puis MyMemory si Lingva échoue. Source : toujours l'anglais (lang/en).

On ne traduit que les clés modifiées : une clé est « à faire » si son texte anglais n'a pas la même empreinte que celle
enregistrée à la dernière traduction (_state.json), ou si elle n'a pas encore de traduction. Les clés qui ont une
correction manuelle sont sautées, et la correction n'est jamais touchée. Les {variables} sont protégées pendant l'envoi."""
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque

from core import config, i18n
from . import layers

log = logging.getLogger("traduction")
DELAY = 0.3                       # pause entre deux requêtes (les deux services gratuits limitent le débit)
CHUNK = 450                       # MyMemory n'accepte pas plus de ~500 caractères par requête


class Fail(Exception):
    pass


class Unavailable(Fail):
    """Le moteur ne peut pas répondre pour l'instant (quota atteint, instances au repos, désactivé) : inutile d'insister."""


class Busy(Exception):
    pass


class NotWritable(Exception):
    """Le service ne peut pas écrire dans le dossier de langues (par exemple pa/ appartient à root)."""

    def __init__(self, tree):
        super().__init__(tree)
        self.tree = tree


def writable(tree, lang=None):
    """Peut-on écrire les traductions automatiques de cet arbre (et de cette langue, si son dossier existe déjà) ?"""
    paths = [layers.root(tree)]
    if lang:
        paths.append(os.path.join(layers.root(tree), lang))
    return all(os.access(p, os.W_OK | os.X_OK) for p in paths if os.path.isdir(p))


def http_get(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": "home-server/2 translation", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(200_000).decode("utf-8", "replace")


transport = http_get              # remplaçable dans les tests


DEFAULT_LINGVA = ("https://translate.plausibility.cloud", "https://lingva.lunar.icu", "https://translate.igna.wtf",
                  "https://lingva.garudalinux.org", "https://translate.dr460nf1r3.org", "https://translate.jae.fi",
                  "https://translate.projectsegfau.lt")
DEAD_FOR = 300                    # une instance Lingva qui échoue est laissée de côté 5 minutes (sinon chaque clé attendrait son délai)
_dead = {}


_BASE_RE = re.compile(r"^(https://[^/\s]+|http://(127\.0\.0\.1|localhost)(:\d{1,5})?)$")


def lingva_bases():
    """Instances Lingva essayées dans l'ordre : LINGVA_URLS du .env (adresses séparées par des virgules : https://…, ou une
    instance sur cette machine : http://127.0.0.1:3000), sinon la liste par défaut. « off » : pas de Lingva du tout."""
    raw = config.get("LINGVA_URLS", "").strip()
    if raw.lower() in ("off", "none", "-"):
        return []
    bases = [b.strip().rstrip("/") for b in raw.split(",")]
    return [b for b in bases if _BASE_RE.match(b)] or list(DEFAULT_LINGVA)


def _lingva(text, src, dst):
    now, errors, usable = time.time(), [], 0
    bases = lingva_bases()
    if not bases:
        raise Unavailable("lingva: off")
    for base in bases:
        host = base.split("//", 1)[1]
        if _dead.get(base, 0) > now:
            continue
        usable += 1
        try:
            d = json.loads(transport("%s/api/v1/%s/%s/%s" % (base, src, dst, urllib.parse.quote(text, safe="")), 8))
            out = d.get("translation") if isinstance(d, dict) else None
        except (OSError, ValueError) as e:
            errors.append(f"{host}: {type(e).__name__}")
            _dead[base] = now + DEAD_FOR
            continue
        if out:
            _dead.pop(base, None)
            return out
        errors.append(f"{host}: empty")
        _dead[base] = now + DEAD_FOR
    if not usable:
        raise Unavailable("lingva: all instances are resting for a few minutes")
    raise Fail("lingva: " + "; ".join(errors))


_NEXT = re.compile(r"NEXT AVAILABLE IN (\d+) HOURS? (\d+) MINUTES? (\d+) SECONDS?", re.I)


def _pause_path():
    return os.path.join(config.DATA_DIR, "traduction", "mymemory_pause.json")


def mymemory_pause():
    """(heure de reprise, raison) si MyMemory est en pause, sinon None. La pause survit à un redémarrage du site."""
    d = layers.read_json(_pause_path())
    until = d.get("until")
    if isinstance(until, (int, float)) and until > time.time():
        return until, str(d.get("why", ""))
    return None


def _pause_mymemory(seconds, why):
    layers.write_json(_pause_path(), {"until": time.time() + seconds, "why": why})
    return time.strftime("%H:%M", time.localtime(time.time() + seconds))


def _quota_wait(*texts):
    """Délai donné par MyMemory (« NEXT AVAILABLE IN 05 HOURS 59 MINUTES… »), sinon jusqu'à minuit UTC (au moins 1 h)."""
    for t in texts:
        m = _NEXT.search(t or "")
        if m:
            h, mi, sec = (int(x) for x in m.groups())
            return h * 3600 + mi * 60 + sec + 60
    return max(3600, 86400 - time.time() % 86400)


def _mymemory(text, src, dst):
    pause = mymemory_pause()
    if pause:
        raise Unavailable("mymemory: paused until %s (%s)" % (time.strftime("%H:%M", time.localtime(pause[0])), pause[1]))
    params = {"q": text, "langpair": f"{src}|{dst}"}
    if config.get("MYMEMORY_EMAIL").strip():                 # un e-mail valide relève la limite quotidienne (5 000 -> 50 000 caractères)
        params["de"] = config.get("MYMEMORY_EMAIL").strip()
    try:
        raw = transport("https://api.mymemory.translated.net/get?" + urllib.parse.urlencode(params))
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            at = _pause_mymemory(3600, f"HTTP {e.code}")
            raise Unavailable(f"mymemory: HTTP {e.code}, paused until {at}")
        raise
    d = json.loads(raw)
    out = ((d.get("responseData") or {}).get("translatedText")) if isinstance(d, dict) else None
    try:
        status = int(d.get("responseStatus", 0))
    except (TypeError, ValueError, AttributeError):
        status = 0
    if status == 429 or "MYMEMORY WARNING" in (out or "").upper():
        at = _pause_mymemory(_quota_wait(out, d.get("responseDetails") if isinstance(d, dict) else ""), "daily quota reached")
        raise Unavailable(f"mymemory: daily quota reached, paused until {at}")
    if status != 200 or not out:
        raise Fail("mymemory")
    return out


CHAIN = (("lingva", _lingva), ("mymemory", _mymemory))


def _protect(text):
    tokens = layers.PH_RE.findall(text)
    for i, ph in enumerate(tokens):
        text = text.replace(ph, f"ZQX{i}ZQX", 1)
    return text, tokens


def _restore(text, tokens):
    for i, ph in enumerate(tokens):
        text, n = re.subn(f"ZQX{i}ZQX", lambda _m, ph=ph: ph, text, count=1, flags=re.I)
        if n != 1:
            return None
    return text


def _chunks(text):
    if len(text) <= CHUNK:
        return [text]
    parts, cur = [], ""
    for sentence in re.split(r"(?<=[.!?]) ", text):
        if cur and len(cur) + len(sentence) + 1 > CHUNK:
            parts.append(cur)
            cur = sentence
        else:
            cur = f"{cur} {sentence}" if cur else sentence
    return parts + [cur] if cur else parts


def translate(text, src, dst):
    """(texte traduit, moteur). Lève Fail si aucun moteur ne donne un résultat valable."""
    protected, tokens = _protect(text)
    last, skipped, unavailable = None, [], 0
    for name, fn in CHAIN:
        try:
            out = " ".join(fn(c, src, dst) for c in _chunks(protected))
        except Unavailable as e:
            skipped.append(str(e))
            unavailable += 1
            continue
        except (Fail, OSError, ValueError) as e:
            last = e
            skipped.append(str(e) if isinstance(e, Fail) else f"{name}: {type(e).__name__}")
            continue
        restored = _restore(out, tokens)
        if restored is None or not restored.strip():
            last = Fail("variables")
            skipped.append(f"{name}: variables lost")
            continue
        return restored.strip(), name + (f" (after {' | '.join(skipped)})" if skipped else "")
    if unavailable == len(CHAIN):
        raise Unavailable(" | ".join(skipped))
    raise Fail(" | ".join(skipped) or str(last))


def pending_file(tree, lang, file):
    src, auto = layers.source_flat(tree, file), layers.flat(tree, lang, file, False)
    manual = layers.flat(tree, lang, file, True)
    st = layers.state(tree, lang, False).get(file, {})
    todo = []
    for key, text in src.items():
        if not text.strip() or key in manual:
            continue
        hh = layers.h(text)
        if auto.get(key) and st.get(key) == hh:
            continue
        todo.append((key, text, hh))
    return todo


def counts(lang):
    return {tree: sum(len(pending_file(tree, lang, f)) for f in layers.files(tree)) for tree in layers.trees()}


_lock = threading.Lock()
_job = {"running": False, "lang": "", "trees": [], "total": 0, "done": 0, "failed": 0, "log": deque(maxlen=40),
        "started": 0.0, "finished": 0.0, "cancel": False, "pa_push": None, "stopped": "", "error": ""}


def status():
    with _lock:
        out = {k: v for k, v in _job.items() if k != "log"}
        out["log"] = list(_job["log"])
        return out


def _say(line):
    with _lock:
        _job["log"].append(line)


def cancel():
    with _lock:
        _job["cancel"] = True


def start(lang, tree_list):
    site = layers.languages("site")
    if lang == "en" or lang not in site or site[lang]["status"] == "disabled":
        raise ValueError("lang")
    tree_list = [t for t in tree_list if t in layers.trees()]
    if not tree_list:
        raise ValueError("trees")
    for t in tree_list:                                     # avant de dépenser du quota : on vérifie qu'on pourra enregistrer
        if not writable(t, lang):
            raise NotWritable(t)
    with _lock:
        if _job["running"]:
            raise Busy()
        _job.update(running=True, lang=lang, trees=tree_list, total=0, done=0, failed=0, started=time.time(), finished=0.0,
                    cancel=False, pa_push=None, stopped="", error="")
        _job["log"].clear()
    threading.Thread(target=_run, args=(lang, tree_list), daemon=True, name="traduction-auto").start()


def _run(lang, tree_list):
    touched_pa, abort, error = False, "", ""
    try:
        plan = {tree: [(f, pending_file(tree, lang, f)) for f in layers.files(tree)] for tree in tree_list}
        with _lock:
            _job["total"] = sum(len(todo) for items in plan.values() for _f, todo in items)
        for tree, items in plan.items():
            st_all = layers.state(tree, lang, False)
            for file, todo in items:
                if not todo or _job["cancel"] or abort:
                    continue
                data, st = layers.flat(tree, lang, file, False), st_all.setdefault(file, {})
                for key, text, hh in todo:
                    if _job["cancel"] or abort:
                        break
                    try:
                        out, engine = translate(text, "en", lang)
                    except Unavailable as e:                # plus aucun moteur : on s'arrête là, sans insister
                        abort = str(e)
                        _say(f"stopped · {abort}")
                        break
                    except Fail as e:
                        with _lock:
                            _job["failed"] += 1
                        _say(f"{tree}/{file} · {key} · fail ({e})")
                        continue
                    data[key], st[key] = out, hh
                    with _lock:
                        _job["done"] += 1
                    _say(f"{tree}/{file} · {key} · {engine}")
                    time.sleep(DELAY)
                src = layers.source_flat(tree, file)
                try:
                    layers.save_flat(tree, lang, file, False, {k: v for k, v in data.items() if k in src})
                    st_all[file] = {k: v for k, v in st.items() if k in src}
                    layers.save_state(tree, lang, False, st_all)
                except OSError as e:                         # droits insuffisants, disque plein… : on le dit, on n'annonce pas « terminé »
                    error = "not_writable"
                    _say(f"error · cannot write {tree}/{file}: {type(e).__name__}")
                    abort = abort or "write failed"
                    break
                touched_pa = touched_pa or tree == "pa"
            if abort:
                break
    except Exception:                                                  # noqa: BLE001 : le service ne doit jamais tomber
        log.exception("traduction automatique interrompue")
        _say("error")
    finally:
        i18n.reset()
        push = layers.request_pa_push() if touched_pa else None
        with _lock:
            _job.update(running=False, finished=time.time(), pa_push=push, stopped="" if error else abort, error=error)
