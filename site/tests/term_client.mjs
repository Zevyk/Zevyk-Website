// Client WebSocket de test (WebSocket intégré à Node 22+) : joue des étapes puis imprime un résumé JSON.
// usage : node term_client.mjs <url> '<étapes JSON>'   étapes : {"send": "texte"} {"resize": [col, lig]} {"wait": ms} {"close": true}
const [url, stepsJson] = process.argv.slice(2);
const steps = JSON.parse(stepsJson || "[]");
const ws = new WebSocket(url);
ws.binaryType = "arraybuffer";
const dec = new TextDecoder(), enc = new TextEncoder();
let out = "", ctrl = [], opened = false, finished = false;
const finish = (code) => {
  if (finished) return;
  finished = true;
  console.log(JSON.stringify({ ctrl, out, code, opened }));
  process.exit(0);
};
ws.onopen = async () => {
  opened = true;
  for (const s of steps) {
    if (s.send !== undefined) ws.send(enc.encode(s.send));
    else if (s.resize) ws.send(JSON.stringify({ resize: s.resize }));
    else if (s.wait) await new Promise((r) => setTimeout(r, s.wait));
    else if (s.close) { ws.close(1000); }
  }
};
ws.onmessage = (e) => {
  if (typeof e.data === "string") ctrl.push(JSON.parse(e.data));
  else out += dec.decode(new Uint8Array(e.data));
};
ws.onclose = (e) => finish(e.code);
setTimeout(() => finish("timeout"), 20000);
