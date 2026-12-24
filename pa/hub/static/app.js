// Application installable : service worker, et bouton de « Mon compte ».
(() => {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").then(() => navigator.serviceWorker.ready).then(reg => {
      const lang = document.documentElement.lang;
      try {   // la copie hors ligne suit la langue choisie
        if (localStorage.getItem("app-lang") !== lang) { reg.active.postMessage("refresh"); localStorage.setItem("app-lang", lang); }
      } catch (e) {}
    }).catch(() => {});
  }
  const box = document.getElementById("app-box");
  if (!box) return;
  const btn = document.getElementById("app-install"), show = id => { document.getElementById(id).hidden = false; };
  if (matchMedia("(display-mode: standalone)").matches || navigator.standalone) return show("app-done");
  const ua = navigator.userAgent;
  const help = /iPhone|iPad/.test(ua) ? "app-ios" : /Android/.test(ua) ? "app-other"
    : /Linux/.test(ua) ? "app-linux" : "app-other";
  show(help);
  let prompt = null;
  addEventListener("beforeinstallprompt", e => {
    e.preventDefault(); prompt = e; btn.hidden = false; document.getElementById(help).hidden = true;
  });
  btn.addEventListener("click", async () => { if (!prompt) return; prompt.prompt(); await prompt.userChoice; prompt = null; btn.hidden = true; });
  addEventListener("appinstalled", () => { btn.hidden = true; show("app-done"); });
})();
