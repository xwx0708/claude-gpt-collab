// Inspect the app window over CDP: node scripts/cdp_check.mjs <port> <out.png> [js-expression]
// Takes a real rendered screenshot of the WebView and evaluates an optional expression.
const [port = "9333", out = "window.png", expr] = process.argv.slice(2);
const fs = await import("node:fs");

const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const page = targets.find(t => t.type === "page");
if (!page) throw new Error("no page target");
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let id = 0;
const pending = new Map();
ws.onmessage = (m) => { const d = JSON.parse(m.data); if (pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); } };
const send = (method, params = {}) => new Promise(res => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });

const rightClick = process.env.RIGHT_CLICK; // "x,y": dispatch a real right click before the screenshot
if (rightClick) {
  const [x, y] = rightClick.split(",").map(Number);
  for (const type of ["mousePressed", "mouseReleased"])
    await send("Input.dispatchMouseEvent", { type, x, y, button: "right", clickCount: 1 });
  await new Promise(r => setTimeout(r, 300));
}
if (expr) {
  const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true, replMode: true });
  console.log(JSON.stringify(r.result?.result?.value ?? r.result, null, 2));
}
const shot = await send("Page.captureScreenshot", { format: "png" });
fs.writeFileSync(out, Buffer.from(shot.result.data, "base64"));
console.log("saved", out);
ws.close();
