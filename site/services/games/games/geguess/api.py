# coding: utf-8
"""Quel pays ? : partie serveur du géoguesseur (la réponse reste ICI, jamais dans le navigateur).

Une partie = 5 manches. À chaque manche le serveur :
  1. tire un pays (au hasard, un peu favorable aux grands pays), puis un monument (Wikidata + Wikimedia Commons) ;
  2. télécharge l'image EN MÉMOIRE (jamais sur la clé), la ressert sous un identifiant aléatoire (aucun nom de fichier,
     aucune métadonnée GPS si Pillow est installé) et l'oublie à la fin de la partie ou au bout de quelques minutes ;
  3. attend la réponse du joueur (un code pays), calcule les points et révèle le lieu, l'auteur et la licence de la photo.
Trois choses cachent l'attente : la manche suivante est préparée PENDANT que le joueur réfléchit ; un petit fil prépare peu à peu la liste
de monuments de chaque pays ; et une réserve de quelques images déjà téléchargées (en RAM) attend le prochain joueur.
Points d'une manche : distance (entre le monument et le pays choisi : 0 km si c'est le bon), bonus « bon continent », bonus « pays
frontalier » (le pays choisi touche le bon) ou bonus « bon pays » (qui vaut plus), et pour le bon pays un bonus de rapidité. Le chrono
démarre quand l'image est affichée chez le joueur (action « ready ») : un réseau lent ne le pénalise pas. Le client n'envoie jamais de score : le total est calculé ici et
enregistré par ctx.submit_score().

Réseau (sortant seulement) : query.wikidata.org, commons.wikimedia.org, raw.githubusercontent.com (carte du monde Natural Earth,
téléchargée UNE fois dans data/games/geoguesseur/world.json ; on peut aussi y déposer soi-même ne_countries.geojson). Les listes de
monuments par pays sont gardées dans data/games/geoguesseur/pools/ (petits fichiers, écrits une fois par pays).

Actions (POST /api/g/geoguesseur/<action>) : world, start, guess, next.   Image : GET /api/g/geoguesseur/media/<jeton>."""
import json
import logging
import math
import os
import random
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html import unescape

log = logging.getLogger("games.geo")
HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))

ROUNDS = 5
COUNTRY_PTS, BORDER_PTS, CONTINENT_PTS, DISTANCE_PTS, DISTANCE_KM = 2000, 1000, 500, 2000, 1500    # la distance perd 63 % tous les 1 500 km
SPEED_PTS, FAST_S, SLOW_S, READY_MAX_S = 500, 5, 60, 10     # bonus de rapidité (bon pays seulement) : plein jusqu'à 5 s, nul à 60 s
MAX_SCORE = ROUNDS * (COUNTRY_PTS + CONTINENT_PTS + DISTANCE_PTS + SPEED_PTS)   # borne technique du score enregistré (jamais affichée)
START_EVERY = 4                                  # secondes minimum entre deux parties d'un même joueur
IDLE_S, MEDIA_TTL = 30 * 60, 15 * 60
MAX_MEDIA, MAX_MEDIA_BYTES = 40, 24_000_000      # plafond d'images gardées en RAM (nombre, octets)
POOL_AGE, POOL_MIN = 90 * 86400, 8               # une liste de monuments est refaite après 90 jours ; on arrête d'élargir la recherche à 8 monuments
STOCK_SIZE, STOCK_IDLE_S = 8, 1800               # images prêtes en RAM (~2 Mo) ; le remplissage s'arrête 30 min après le dernier joueur
WARM_EVERY = 8                                   # secondes entre deux pays préparés par le fil d'arrière-plan
EXCLUDED = {"AQ", "TF", "HM", "GS", "BV", "UM", "SH", "IO", "PN", "AX", "CX", "CC", "NF", "FK", "SJ"}
CONTINENTS = {"africa": "af", "asia": "as", "europe": "eu", "north america": "na", "south america": "sa", "oceania": "oc"}
WORLD_W, LAT_TOP, LAT_BOTTOM = 1000.0, 84.0, -58.0
WORLD_H = round((LAT_TOP - LAT_BOTTOM) * WORLD_W / 360.0, 1)
NE_URLS = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson",
           "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson")
SPARQL = "https://query.wikidata.org/sparql"
COMMONS = "https://commons.wikimedia.org"
WORLD_V, POOL_V = 3, 2                           # versions des fichiers en cache (changer = refaire)
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
IMG_MAGIC = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"RIFF", "image/webp"))


class GeoError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


# ── Réseau (une seule porte : les tests la remplacent) ───────────────────────
def _http(url, timeout=25, max_bytes=8_000_000, headers=None):
    contact = _env("GEO_CONTACT") or "https://github.com/zevyk/zevyk-website"
    req = urllib.request.Request(url, headers={"User-Agent": f"ZevykHome/1.0 ({contact}; projet perso)", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(max_bytes + 1)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise GeoError("net", 502) from e
    if len(data) > max_bytes:
        raise GeoError("too_big", 502)
    return data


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


# ── Géométrie ────────────────────────────────────────────────────────────────
def _simplify(ring, tol):
    """Douglas-Peucker itératif (pas de récursion : les côtes sont longues)."""
    n = len(ring)
    if n < 5:
        return ring
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack, t2 = [(0, n - 1)], tol * tol
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = ring[a], ring[b]
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        far, best = -1, t2
        for i in range(a + 1, b):
            px, py = ring[i]
            if L == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                u = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
                d = (px - ax - u * dx) ** 2 + (py - ay - u * dy) ** 2
            if d > best:
                far, best = i, d
        if far >= 0:
            keep[far] = True
            stack += [(a, far), (far, b)]
    return [p for p, k in zip(ring, keep) if k]


def _bbox(ring):
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _inside(ring, lon, lat):
    inside, j = False, len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _haversine(a, b):
    """Distance en km entre (lon, lat) a et b."""
    la1, lo1, la2, lo2 = map(math.radians, (a[1], a[0], b[1], b[0]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def _px(lon, lat):
    return (lon + 180.0) * WORLD_W / 360.0, (LAT_TOP - lat) * WORLD_W / 360.0


# ── Carte du monde (Natural Earth) : construite une fois, gardée en cache ────
class World:
    def __init__(self, countries):
        self.countries = {c["c"]: c for c in countries}
        self.bounds = {c["c"]: [_bbox(r) for r in c["rings"]] for c in countries}
        self.payload = self._payload(countries)

    def _payload(self, countries):
        out = []
        for c in countries:
            big = max(c["rings"], key=lambda r: (_bbox(r)[2] - _bbox(r)[0]) * (_bbox(r)[3] - _bbox(r)[1]))
            bx0, by0, bx1, by1 = _bbox(big)
            small = max(bx1 - bx0, by1 - by0) < 3.0
            parts = []
            for ring in c["rings"]:
                x0, y0, x1, y1 = _bbox(ring)
                w, h = x1 - x0, y1 - y0
                if max(w, h) < 0.8 and (small or ring is big):          # micro-États et îlots : un carré cliquable
                    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                    ring = [[cx - .4, cy - .4], [cx + .4, cy - .4], [cx + .4, cy + .4], [cx - .4, cy + .4]]
                elif max(w, h) < 0.25 and ring is not big:                # îlot sans intérêt pour un pays plus grand
                    continue
                else:
                    ring = _simplify(ring, 0.12)
                if len(ring) < 3:
                    continue
                pts = [_px(*p) for p in ring]
                parts.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + "Z")
            if not parts:
                continue
            area = (bx1 - bx0) * (by1 - by0)
            out.append((area, {"c": c["c"], "fr": c["fr"], "en": c["en"], "d": "".join(parts),
                               "pt": [round(v, 1) for v in _px(*c["pt"])]}))
        out.sort(key=lambda t: -t[0])                                     # les grands d'abord : les petits restent cliquables par-dessus
        return {"w": WORLD_W, "h": WORLD_H, "countries": [o for _, o in out]}

    def km_to(self, code, lon, lat):
        """0 si le point (lon, lat) est dans le pays ; sinon distance en km jusqu'à sa frontière."""
        if self.locate(code, lon, lat):
            return 0.0
        kx, ky = 111.32 * max(0.05, math.cos(math.radians(lat))), 110.57
        best, near = 1e12, []
        for ring in self.countries[code]["rings"]:
            prev = None
            for x, y in ring:
                px, py = ((x - lon + 180.0) % 360.0 - 180.0) * kx, (y - lat) * ky       # plan local centré sur le point
                if prev is not None:
                    ax, ay = prev
                    vx, vy = px - ax, py - ay
                    L = vx * vx + vy * vy
                    t = 0.0 if L == 0 else max(0.0, min(1.0, -(ax * vx + ay * vy) / L))
                    best = min(best, math.hypot(ax + t * vx, ay + t * vy))
                prev = (px, py)
                near.append((x, y))
        if best > 1500:                                                   # loin : le plan local déforme, on reprend en grand cercle
            best = min(_haversine((lon, lat), p) for p in near)
        return best

    def locate(self, code, lon, lat):
        """Le point (lon, lat) est-il dans ce pays ?"""
        c = self.countries.get(code)
        if not c:
            return False
        for ring, (x0, y0, x1, y1) in zip(c["rings"], self.bounds[code]):
            if x0 <= lon <= x1 and y0 <= lat <= y1 and _inside(ring, lon, lat):
                return True
        return False


def _neighbours(shapes):
    """Pays qui se touchent : deux pays sont frontaliers si deux de leurs points sont à moins de ~5 km (hachage en cases de 0,1°).
    La mer ne compte pas : la France et le Royaume-Uni ne sont pas frontaliers, l'Espagne et le Maroc le sont (Ceuta, Melilla)."""
    cell, thr2, grid = 0.1, 0.05 ** 2, {}
    for code, rings in shapes.items():
        for ring in rings:
            for x, y in ring:
                grid.setdefault((int(x // cell), int(y // cell)), []).append((code, x, y))
    nb = {c: set() for c in shapes}
    for code, rings in shapes.items():
        for ring in rings:
            for x, y in ring:
                cx, cy = int(x // cell), int(y // cell)
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for oc, ox, oy in grid.get((cx + dx, cy + dy), ()):
                            if oc != code and oc not in nb[code] and (x - ox) ** 2 + (y - oy) ** 2 <= thr2:
                                nb[code].add(oc)
                                nb[oc].add(code)
    return nb


def _parse_world(raw):
    """GeoJSON Natural Earth -> liste de pays {c, fr, en, pop, pt, rings} (anneaux extérieurs, simplifiés)."""
    data = json.loads(raw)
    merged, shapes = {}, {}
    for feat in data.get("features", []):
        props = {str(k).lower(): v for k, v in (feat.get("properties") or {}).items()}
        code = next((str(props[k]).upper() for k in ("iso_a2_eh", "iso_a2", "wb_a2") if re.fullmatch(r"[A-Za-z]{2}", str(props.get(k) or ""))), None)
        geom = feat.get("geometry") or {}
        polys = geom.get("coordinates") or []
        if geom.get("type") == "Polygon":
            polys = [polys]
        elif geom.get("type") != "MultiPolygon":
            continue
        rings, fine = [], []
        for poly in polys:
            if poly and poly[0]:
                ring = [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in poly[0]]
                rings.append(_simplify(ring, 0.03))
                fine.append(_simplify(ring, 0.01))
        if not rings:
            continue
        name_en = str(props.get("name_en") or props.get("name") or props.get("admin") or code)
        entry = {"c": code or "", "fr": str(props.get("name_fr") or name_en), "en": name_en, "pop": float(props.get("pop_est") or 0), "rings": rings,
                 "k": CONTINENTS.get(str(props.get("continent") or "").strip().lower(), "")}
        try:
            entry["pt"] = [float(props["label_x"]), float(props["label_y"])]
        except (KeyError, TypeError, ValueError):
            x0, y0, x1, y1 = _bbox(max(rings, key=len))
            entry["pt"] = [(x0 + x1) / 2, (y0 + y1) / 2]
        if not code:
            continue                                                      # sans code (territoires contestés) : ni dessiné ni jouable
        shapes.setdefault(code, []).extend(fine)
        if code in merged:
            merged[code]["rings"] += rings
            merged[code]["pop"] += entry["pop"]
        else:
            merged[code] = entry
    nb = _neighbours(shapes)
    out = [c for code, c in merged.items() if code not in EXCLUDED]
    for c in out:
        c["nb"] = sorted(n for n in nb[c["c"]] if n in merged and n not in EXCLUDED)
    if len(out) < 20:
        raise GeoError("world_invalid", 500)
    return out


# ── État partagé ─────────────────────────────────────────────────────────────
_lock = threading.RLock()
_world = None
_world_state = {"building": False, "error": None}
_media = {}                    # jeton -> {data, mime, uid, exp}
_sessions = {}                 # id joueur -> partie
_last_start, _last_prep = {}, {}
_dead = {}                     # pays sans lieu utilisable -> jusqu'à quand on l'évite
_pools = {}                    # pays -> monuments, gardé en RAM
_warm_set = set()              # pays dont la liste est prête (RAM ou disque) : on les préfère, ils ne font pas attendre Wikidata
_net = threading.Semaphore(3)  # au plus 3 parties en train de télécharger en même temps
_wd_lock = threading.Lock()    # Wikidata : une requête à la fois


def _world_path(ctx):
    return os.path.join(ctx.data_dir, "world.json")


def _build_world(ctx):
    try:
        local = os.path.join(ctx.data_dir, "ne_countries.geojson")
        if os.path.isfile(local):
            with open(local, "rb") as f:
                countries = _parse_world(f.read())
        else:
            urls = [u for u in (_env("GEO_COUNTRIES_URL"),) if u] + list(NE_URLS)
            countries, last = None, None
            for url in urls:
                try:
                    countries = _parse_world(_http(url, timeout=90, max_bytes=60_000_000))
                    break
                except (GeoError, ValueError) as e:
                    last = e
            if countries is None:
                raise last or GeoError("net", 502)
        os.makedirs(ctx.data_dir, exist_ok=True)
        tmp = _world_path(ctx) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": WORLD_V, "countries": countries}, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, _world_path(ctx))
        _set_world(countries)
        _world_state["error"] = None
    except Exception as e:                                                # noqa: BLE001
        log.error("carte du monde : %s", e)
        _world_state["error"], _world_state["at"] = str(e) or e.__class__.__name__, time.time()
    finally:
        _world_state["building"] = False


def _set_world(countries):
    global _world
    w = World(countries)
    with _lock:
        _world = w


def _get_world(ctx):
    """La carte, ou None + construction en arrière-plan (première utilisation : quelques dizaines de secondes sur un Pi)."""
    with _lock:
        if _world is not None:
            return _world
        if _world_state["building"] or (_world_state["error"] and time.time() - _world_state.get("at", 0) < 60):
            return None                                                   # en cours, ou échec récent : on ne harcèle pas le réseau
        try:
            with open(_world_path(ctx), encoding="utf-8") as f:
                cached = json.load(f)
            if cached["v"] != WORLD_V:
                raise ValueError("ancienne version")
            _set_world(cached["countries"])
            return _world
        except (OSError, ValueError, KeyError):
            pass                                                          # absente ou d'une ancienne version : on la refait
        _world_state["building"], _world_state["error"] = True, None
    threading.Thread(target=_build_world, args=(ctx,), daemon=True, name="geo-world").start()
    return None


# ── Images en RAM ────────────────────────────────────────────────────────────
def _sweep():
    now = time.time()
    with _lock:
        for k in [k for k, v in _media.items() if v["exp"] < now]:
            del _media[k]
        while len(_media) > MAX_MEDIA or sum(len(v["data"]) for v in _media.values()) > MAX_MEDIA_BYTES:
            del _media[min(_media, key=lambda k: _media[k]["exp"])]


def _store_image(uid, data, mime):
    token = secrets.token_urlsafe(14)
    with _lock:
        _media[token] = {"data": data, "mime": mime, "uid": uid, "exp": time.time() + MEDIA_TTL}
    _sweep()
    return token


def _drop_images(sess):
    sess["dead"] = True                                                   # une manche en préparation sera jetée ; la partie ne répondra plus
    with _lock:
        for token in sess.get("tokens", []):
            _media.pop(token, None)
        sess["tokens"] = []


def media(ctx, token):
    """Image d'une manche : seulement pour le joueur à qui elle a été tirée."""
    with _lock:
        m = _media.get(token)
    if not m or m["uid"] != ctx.user.id or m["exp"] < time.time():
        return None
    return m["data"], m["mime"]


def _prepare_image(data):
    """Vérifie que c'est une image, la réduit et en retire les métadonnées (EXIF/GPS) si Pillow est là."""
    mime = next((m for magic, m in IMG_MAGIC if data.startswith(magic)), None)
    if not mime or (mime == "image/webp" and data[8:12] != b"WEBP"):
        raise GeoError("bad_image", 502)
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(data))
        img.load()
        img = img.convert("RGB")
        img.thumbnail((1280, 1280))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True)
        return out.getvalue(), "image/jpeg"
    except ImportError:
        return data, mime
    except Exception as e:                                                # noqa: BLE001
        raise GeoError("bad_image", 502) from e


# ── Wikidata / Commons : monuments ───────────────────────────────────────────
def _sparql(query):
    url = SPARQL + "?" + urllib.parse.urlencode({"query": query, "format": "json"})
    with _wd_lock:
        raw = _http(url, timeout=30, max_bytes=6_000_000, headers={"Accept": "application/sparql-results+json"})
    try:
        return json.loads(raw)["results"]["bindings"]
    except (ValueError, KeyError) as e:
        raise GeoError("net", 502) from e


_Q = '''SELECT ?item ?itemLabel ?image WHERE {{
  ?country wdt:P297 "{cc}" .
  ?item wdt:P17 ?country ; wdt:P18 ?image ; {cond} .
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "fr,en". }}
}} LIMIT 120'''
MONUMENT_QUERIES = (
    "wdt:P1435 wd:Q9259",                                                  # patrimoine mondial de l'UNESCO
    "wdt:P1435 ?statut",                                                   # tout patrimoine protégé
    "wdt:P31 wd:Q570116",                                                  # attraction touristique
    "wdt:P31 ?type . VALUES ?type { wd:Q4989906 wd:Q23413 wd:Q16560 wd:Q44539 wd:Q2977 wd:Q32815 wd:Q39715 wd:Q12280 }",
)


def _pool_file(ctx, cc):
    return os.path.join(ctx.data_dir, "pools", f"m_{cc}.json")


def _pool_fresh(ctx, cc):
    try:
        with open(_pool_file(ctx, cc), encoding="utf-8") as f:
            data = json.load(f)
        return data if data.get("v") == POOL_V and time.time() - data.get("built", 0) < POOL_AGE else None
    except (OSError, ValueError):
        return None


def _load_pool(ctx, cc):
    """Monuments d'un pays : RAM, puis disque, puis construction (une fois par pays, refaite tous les 90 jours)."""
    with _lock:
        if cc in _pools:
            return _pools[cc]
    data = _pool_fresh(ctx, cc)
    if data is not None:
        items = data["items"]
    else:
        items = _build_monuments(cc)
        path = _pool_file(ctx, cc)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": POOL_V, "built": time.time(), "items": items}, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    with _lock:
        _pools[cc] = items
        if items:
            _warm_set.add(cc)
    return items


def _scan_pools(ctx):
    """Au démarrage : quels pays ont déjà une liste sur le disque (un fichier vide pèse moins de 100 octets)."""
    folder = os.path.join(ctx.data_dir, "pools")
    try:
        for name in os.listdir(folder):
            m = re.fullmatch(r"m_([A-Z]{2})\.json", name)
            if m and os.path.getsize(os.path.join(folder, name)) > 100:
                _warm_set.add(m.group(1))
    except OSError:
        pass


_Q = '''SELECT ?item ?itemLabel ?image ?coord WHERE {{
  ?country wdt:P297 "{cc}" .
  ?item wdt:P17 ?country ; wdt:P18 ?image ; wdt:P625 ?coord ; {cond} .
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "fr,en". }}
}} LIMIT 80'''
MONUMENT_QUERIES = (
    "wdt:P1435 wd:Q9259",                                                  # patrimoine mondial de l'UNESCO
    "wdt:P1435 ?statut",                                                   # tout patrimoine protégé
    "wdt:P31 wd:Q570116",                                                  # attraction touristique
    "wdt:P31 ?type . VALUES ?type { wd:Q4989906 wd:Q23413 wd:Q16560 wd:Q44539 wd:Q2977 wd:Q32815 wd:Q39715 wd:Q12280 }",
)


def _build_monuments(cc):
    seen, items, failed = set(), [], None
    for cond in MONUMENT_QUERIES:
        try:
            rows = _sparql(_Q.format(cc=cc, cond=cond))
        except GeoError as e:                                             # requête trop lente : on tente la suivante
            failed = e
            continue
        for row in rows:
            qid = row["item"]["value"].rsplit("/", 1)[-1]
            name = urllib.parse.unquote(row["image"]["value"].rsplit("/", 1)[-1])
            m = re.match(r"Point\(([-\d.eE+]+) ([-\d.eE+]+)\)", row.get("coord", {}).get("value", ""))
            if qid in seen or not m or not name.lower().endswith(IMG_EXT):
                continue
            seen.add(qid)
            label = row.get("itemLabel", {}).get("value", "")
            items.append({"l": "" if re.fullmatch(r"Q\d+", label) else label, "f": name, "lon": float(m.group(1)), "lat": float(m.group(2))})
        if len(items) >= POOL_MIN:
            break
    if not items and failed:
        raise failed                                                      # panne passagère : on ne garde PAS une liste vide en cache
    return items


def _commons_credit(name):
    """Auteur et licence d'une photo de Commons (affichés après la réponse)."""
    credit = {"title": None, "author": None, "license": None, "source": "Wikimedia Commons",
              "url": COMMONS + "/wiki/File:" + urllib.parse.quote(name.replace(" ", "_"))}
    try:
        q = urllib.parse.urlencode({"action": "query", "titles": "File:" + name, "prop": "imageinfo", "iiprop": "extmetadata",
                                    "format": "json", "formatversion": "2"})
        meta = json.loads(_http(COMMONS + "/w/api.php?" + q, timeout=15, max_bytes=400_000))["query"]["pages"][0]["imageinfo"][0]["extmetadata"]
        clean = lambda k: re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", meta.get(k, {}).get("value", "")))).strip() or None   # noqa: E731
        credit["author"], credit["license"] = clean("Artist"), clean("LicenseShortName")
    except (GeoError, ValueError, KeyError, IndexError):
        pass
    return credit


def _round_monument(ctx, world, cc, used):
    """Un monument du pays : sa position doit tomber dans le pays (sinon Wikidata s'est trompé de pays : on l'écarte)."""
    pool = [m for m in _load_pool(ctx, cc) if m["f"] not in used and world.locate(cc, m["lon"], m["lat"])]
    random.shuffle(pool)
    for item in pool[:4]:
        box = {}
        th = threading.Thread(target=lambda: box.update(c=_commons_credit(item["f"])), daemon=True)
        th.start()                                                         # les crédits se cherchent pendant que l'image se télécharge
        try:
            url = COMMONS + "/wiki/Special:FilePath/" + urllib.parse.quote(item["f"].replace(" ", "_")) + "?width=1024"
            data, mime = _prepare_image(_http(url, timeout=14, max_bytes=6_000_000))
        except GeoError:
            continue
        th.join(10)
        return {"data": data, "mime": mime, "place": item["l"], "key": item["f"], "lon": item["lon"], "lat": item["lat"],
                "credit": box.get("c") or {"title": None, "author": None, "license": None, "source": "Wikimedia Commons", "url": COMMONS + "/wiki/File:" + urllib.parse.quote(item["f"].replace(" ", "_"))}}
    raise GeoError("no_place", 502)


# ── Déroulé d'une partie ─────────────────────────────────────────────────────
def _pick_country(world, used_c):
    now = time.time()
    pool = [c for c in world.countries.values() if c["c"] not in used_c and _dead.get(c["c"], 0) < now]
    if not pool:
        raise GeoError("no_place", 502)
    hot = [c for c in pool if c["c"] in _warm_set]
    if len(hot) >= 12:                                                    # assez de pays prêts : on évite ceux qui feraient attendre Wikidata
        pool = hot
    return random.choices(pool, weights=[(c["pop"] + 5e5) ** 0.35 for c in pool])[0]


_stock = []                    # manches déjà tirées, image téléchargée et nettoyée (octets en RAM), pas encore attribuées à un joueur
_stock_state = {"on": False, "last": 0.0}


def _draw_round(ctx, world, used_c, used_k):
    """Une manche : prise dans la réserve si elle en a une qui convient (instantané), sinon tirée et téléchargée à la demande."""
    _touch_stock(ctx, world)
    with _lock:
        for i, r in enumerate(_stock):
            if r["country"] not in used_c and r["key"] not in used_k:
                return _stock.pop(i)
    return _draw_live(ctx, world, used_c, used_k)


def _fill_once(ctx, world):
    """Ajoute une manche à la réserve (autre pays que celles déjà en réserve)."""
    with _lock:
        used_c, used_k = {r["country"] for r in _stock}, {r["key"] for r in _stock}
    r = _draw_live(ctx, world, used_c, used_k)
    with _lock:
        _stock.append(r)


def _stock_loop(ctx, world):
    try:
        while time.time() - _stock_state["last"] < STOCK_IDLE_S:
            if len(_stock) < STOCK_SIZE:
                try:
                    _fill_once(ctx, world)
                except Exception as e:                                    # noqa: BLE001
                    log.info("réserve d'images : %s", e)
                    time.sleep(20)
            else:
                time.sleep(3)
    finally:
        _stock_state["on"] = False


def _touch_stock(ctx, world):
    """Un joueur est là : on garde la réserve pleine (le fil s'endort 30 min après le dernier joueur)."""
    _stock_state["last"] = time.time()
    with _lock:
        if _stock_state["on"] or os.environ.get("GEO_NO_WARM"):
            return
        _stock_state["on"] = True
    threading.Thread(target=_stock_loop, args=(ctx, world), daemon=True, name="geo-stock").start()


def _draw_live(ctx, world, used_c, used_k):
    """Tire un pays et un monument, télécharge l'image : plusieurs essais, un pays sans monument utilisable est écarté un moment."""
    last = GeoError("no_place", 502)
    with _net:
        for _ in range(6):
            c = _pick_country(world, used_c)
            try:
                r = _round_monument(ctx, world, c["c"], used_k)
            except GeoError as e:
                last = e
                if e.code == "no_place":                                  # pays sans monument utilisable (pas une simple panne réseau)
                    _dead[c["c"]] = time.time() + 6 * 3600
                continue
            r["country"] = c["c"]
            return r
    raise last


def _activate(ctx, sess, r):
    """La manche r (déjà tirée) devient la manche en cours : l'image entre dans la RAM et reçoit son jeton."""
    token = _store_image(ctx.user.id, r.pop("data"), r.pop("mime"))
    sess.setdefault("tokens", []).append(token)
    sess["used_c"].add(r["country"])
    sess["used_k"].add(r["key"])
    sess["cur"], sess["state"], sess["t0"], sess["ready"] = r, "guessing", time.time(), False
    return {"round": len(sess["results"]) + 1, "of": ROUNDS, "score": sess["total"], "image": f"/api/g/{ctx.gid}/media/{token}"}


def _prefetch(ctx, world, sess):
    """Prépare la manche suivante pendant que le joueur réfléchit (au pire, elle est tirée à la demande)."""
    if len(sess["results"]) + 1 >= ROUNDS:
        return
    box = {"done": threading.Event()}
    sess["pre"] = box
    used_c, used_k = set(sess["used_c"]), set(sess["used_k"])

    def work():
        try:
            box["r"] = _draw_round(ctx, world, used_c, used_k)
        except GeoError as e:
            box["err"] = e
        except Exception:                                                 # noqa: BLE001
            log.exception("préparation de la manche suivante")
        finally:
            box["done"].set()
    threading.Thread(target=work, daemon=True, name="geo-prefetch").start()


def _next_round(ctx, world, sess):
    box = sess.pop("pre", None)
    r = None
    if box and box["done"].wait(40) and not sess.get("dead"):
        r = box.get("r")
    if r is None or r["country"] in sess["used_c"]:
        r = _draw_round(ctx, world, sess["used_c"], sess["used_k"])
    info = _activate(ctx, sess, r)
    _prefetch(ctx, world, sess)
    return info


def _score(correct, border, cont_ok, km, seconds=None):
    """Points d'une manche : (bon pays, pays frontalier, continent, distance, rapidité). Le bon pays rapporte tout : bonus, continent, 0 km."""
    speed = 0
    if correct and seconds is not None:
        speed = int(round(SPEED_PTS * (1.0 if seconds <= FAST_S else max(0.0, 1.0 - (seconds - FAST_S) / (SLOW_S - FAST_S)))))
    return (COUNTRY_PTS if correct else 0, BORDER_PTS if border and not correct else 0, CONTINENT_PTS if cont_ok else 0,
            int(round(DISTANCE_PTS * math.exp(-km / DISTANCE_KM))), speed)


# ── Préparation des listes de monuments en arrière-plan ──────────────────────
_warmer = {"on": False}


def _warm(ctx, world):
    """Prépare, un pays toutes les 12 s, la liste de monuments des pays qui n'en ont pas : le jeu n'attend plus Wikidata."""
    try:
        todo = [c["c"] for c in world.countries.values() if _pool_fresh(ctx, c["c"]) is None]
        random.shuffle(todo)
        todo.sort(key=lambda cc: -world.countries[cc]["pop"] * random.uniform(0.3, 1.0))     # les grands pays d'abord, avec un peu de hasard
        for cc in todo:
            time.sleep(WARM_EVERY)
            try:
                _load_pool(ctx, cc)
            except Exception as e:                                        # noqa: BLE001
                log.info("préparation de %s : %s", cc, e)
                time.sleep(60)
    finally:
        _warmer["on"] = False


def _start_warmer(ctx, world):
    with _lock:
        if _warmer["on"] or os.environ.get("GEO_NO_WARM"):
            return
        _warmer["on"] = True
    threading.Thread(target=_warm, args=(ctx, world), daemon=True, name="geo-warm").start()


def _new_session(now):
    return {"results": [], "total": 0, "used_c": set(), "used_k": set(), "tokens": [], "seen": now, "state": "new", "cur": None}


def _session(ctx):
    sess = _sessions.get(ctx.user.id)
    if not sess or sess.get("dead") or time.time() - sess["seen"] > IDLE_S:
        raise GeoError("no_game", 409)
    sess["seen"] = time.time()
    return sess


def handle(ctx, action, data):
    try:
        return _handle(ctx, action, data if isinstance(data, dict) else {})
    except GeoError as e:
        return {"error": e.code}, e.status


def _handle(ctx, action, data):
    world = _get_world(ctx)
    if action == "world":
        if world is None:
            if _world_state["error"] and not _world_state["building"]:
                raise GeoError("world_failed", 503)
            return {"warming": True}
        _scan_pools(ctx)
        _start_warmer(ctx, world)
        return {**world.payload, "rounds": ROUNDS}
    if world is None:
        return {"warming": True}
    uid = ctx.user.id
    with _lock:
        _sweep()
    if action == "prepare":                                               # écran d'accueil : la manche 1 est tirée avant le clic sur « Commencer »
        now = time.time()
        cur = _sessions.get(uid)
        if cur and not cur.get("dead") and (cur["state"] == "new" and now - cur["seen"] < 300 or cur["state"] != "new" and now - cur["seen"] < IDLE_S):
            return {"ok": True}                                           # déjà préparée, ou partie en cours : on n'y touche pas
        if now - _last_prep.get(uid, 0) < 3:
            raise GeoError("busy", 429)
        _last_prep[uid] = now
        if cur:
            _drop_images(cur)
        sess = _new_session(now)
        _sessions[uid] = sess
        _prefetch(ctx, world, sess)
        return {"ok": True}
    if action == "start":
        now = time.time()
        if now - _last_start.get(uid, 0) < START_EVERY:
            raise GeoError("busy", 429)
        _last_start[uid] = now
        sess = _sessions.get(uid)
        if sess and sess["state"] == "new" and not sess.get("dead") and now - sess["seen"] < 300:
            sess["seen"] = now                                            # préparée à l'accueil : la manche 1 est peut-être déjà là
        else:
            if sess:
                _drop_images(sess)
                _sessions.pop(uid, None)                                  # même si le tirage échoue, l'ancienne partie ne reste pas branchée
            sess = _new_session(now)
        info = _next_round(ctx, world, sess)
        _sessions[uid] = sess
        return info
    sess = _session(ctx)
    if action == "ready":                                                 # l'image est affichée : le chrono démarre maintenant (au plus 10 s après l'envoi)
        if sess["state"] == "guessing" and not sess["ready"] and data.get("round") == len(sess["results"]) + 1:
            sess["t0"], sess["ready"] = min(time.time(), sess["t0"] + READY_MAX_S), True
        return {"ok": True}
    if action == "guess":
        code = str(data.get("country") or "").upper()
        if sess["state"] != "guessing" or code not in world.countries:
            raise GeoError("bad_request", 400)
        cur = sess["cur"]
        right, mine = world.countries[cur["country"]], world.countries[code]
        ok = code == cur["country"]
        cont_ok = ok or bool(right["k"] and right["k"] == mine["k"])
        border = not ok and code in right["nb"]
        km = 0.0 if ok else world.km_to(code, cur["lon"], cur["lat"])
        seconds = max(0.0, time.time() - sess["t0"])
        c_pts, b_pts, k_pts, d_pts, s_pts = _score(ok, border, cont_ok, km, seconds)
        pts = c_pts + b_pts + k_pts + d_pts + s_pts
        sess["total"] += pts
        sess["results"].append({"c": cur["country"], "g": code, "ok": ok, "points": pts})
        sess["state"] = "revealed"
        return {"ok": ok, "correct": cur["country"], "guess": code, "continent": right["k"], "guess_continent": mine["k"], "continent_ok": cont_ok,
                "border": border, "distance": int(round(km)), "country_pts": c_pts, "border_pts": b_pts, "continent_pts": k_pts, "distance_pts": d_pts, "speed_pts": s_pts, "seconds": round(seconds, 1), "points": pts,
                "score": sess["total"], "round": len(sess["results"]), "of": ROUNDS, "place": cur["place"], "credit": cur["credit"]}
    if action == "next":
        if sess["state"] != "revealed":
            raise GeoError("bad_request", 400)
        if len(sess["results"]) < ROUNDS:
            return _next_round(ctx, world, sess)
        total, best = sess["total"], None
        _drop_images(sess)
        _sessions.pop(uid, None)
        if total > 0:
            try:
                best = ctx.submit_score(total)
            except Exception:                                             # noqa: BLE001
                log.exception("enregistrement du score")
        return {"final": True, "score": total, "best": best, "results": sess["results"]}
    raise GeoError("not_found", 404)
