# coding: utf-8
"""Test du convertisseur (session simulée, vraies conversions si les outils sont là).  python tests/test_convertisseur.py"""
import io
import os
import shutil
import sys
import tempfile
import time
import types
import zipfile

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "data"), SITE_TMP_DIR=tmp,
                  PA_URL="https://pa.test", PA_SERVER_SECRET="s" * 40, LOCAL_SECRET="l" * 40, DEFAULT_LANG="fr")
os.makedirs(os.path.join(tmp, "data", "themes"))
sys.path.insert(0, HOME)

from PIL import Image  # noqa: E402

from core import auth, registry, sessions, web  # noqa: E402

registry.discover()
user = auth.User(id=1, pseudo="kiwi", email=None, role="user", base_role="user", is_guest=False, lang="fr", theme=None,
                 banned=False, ban_reason="", terms_ok=True)
sessions.get = lambda sid: types.SimpleNamespace(user=user, token="t")
app = web.create_app(registry.get("convertisseur"))
c = app.test_client()
c.environ_base.update(HTTP_X_SID="a", HTTP_X_CSRF_TOKEN=web.csrf_token("a"))


def send(name, data, target):
    return c.post("/api/convert", data={"target": target, "file": (io.BytesIO(data), name)})


def wait():
    for _ in range(300):
        state = c.get("/api/state").get_json()
        if all(j["status"] in ("done", "error") for j in state["jobs"]):
            return state
        time.sleep(0.2)
    raise AssertionError("trop long")


assert c.get("/").status_code == 200
png = io.BytesIO()
Image.new("RGBA", (40, 30), (255, 0, 0, 128)).save(png, "PNG")
assert send("a.png", png.getvalue(), "jpg").status_code == 200
assert send("a.exe", b"x", "jpg").get_json()["error"] == "bad_type"
evil = io.BytesIO()
with zipfile.ZipFile(evil, "w") as z:
    z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
    z.writestr("content.xml", '<a xmlns:x="http://www.w3.org/1999/xlink"><image x:href="file:///etc/passwd"/></a>')
if shutil.which("soffice") or shutil.which("libreoffice"):
    assert send("e.odt", evil.getvalue(), "pdf").get_json()["error"] == "unsafe"
    assert send("t.txt", b"bonjour", "pdf").status_code == 200
if shutil.which("ffmpeg"):
    wav = os.path.join(tmp, "s.wav")
    os.system(f"ffmpeg -loglevel error -f lavfi -i sine=duration=1 {wav}")
    with open(wav, "rb") as f:
        assert send("s.wav", f.read(), "mp3").status_code == 200
    assert send("liste.mp4", b"#EXTM3U\nfile:///etc/passwd\n", "mp3").status_code == 200
state = wait()
for job in state["jobs"]:
    expected = "error" if job["name"].startswith("liste") else "done"
    assert job["status"] == expected, job
    if expected == "done":
        assert c.get("/download/" + job["id"]).status_code == 200
assert state["used"] == sum(j["status"] == "done" for j in state["jobs"])

from conv_lib.check import check_document  # noqa: E402

path = os.path.join(tmp, "evil.odt")
with open(path, "wb") as f:
    f.write(evil.getvalue())
try:
    check_document(path, "odt")
    raise AssertionError("lien externe accepté")
except ValueError:
    pass
print("OK")
