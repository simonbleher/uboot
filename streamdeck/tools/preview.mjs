// Erzeugt preview.html mit Beispiel-Tasten (zum Begutachten der Grafik)
import { C, key } from "../src/render.js";
import fs from "node:fs";
const keys = [
  key({ top: "U-BOOT", big: "ONLINE", bigSize: 30, color: C.ok, sub: "uboot", bottom: "6h 14m" }),
  key({ top: "TEMP", big: "77.4°", bigSize: 42, color: C.hot, bottom: "Last 1.86" }),
  key({ top: "KAMERA", big: "AN", color: C.ok, bottom: "läuft", border: C.ok }),
  key({ top: "VIDEO", big: "▶", bigSize: 56, color: C.sea, bottom: "Browser" }),
  key({ top: "CLIENT", big: "⚓", bigSize: 56, color: C.text, bottom: "öffnen" }),
  key({ top: "SSH", big: ">_", bigSize: 50, bottom: "Terminal" }),
  key({ top: "TEMP", big: "83.1°", bigSize: 42, color: C.bad, bottom: "GEDROSSELT", border: C.bad }),
  key({ top: "KAMERA", big: "AUS", color: C.dim, bottom: "gestoppt" }),
  key({ top: "U-BOOT", big: "OFF", color: C.bad, bottom: "nicht erreichbar", border: C.bad }),
  key({ top: "SERVER", big: "⟳", bigSize: 50, color: C.warn, bottom: "NEUSTART" }),
  key({ top: "PI", big: "↻", bigSize: 50, color: C.warn, bottom: "NEUSTART" }),
  key({ top: "PI", big: "⏻", bigSize: 50, color: C.bad, bottom: "AUS" }),
  key({ top: "PI NEUSTART", big: "SICHER?", bigSize: 30, bg: "#8b1a1a", bottom: "nochmal drücken", border: C.bad }),
  key({ top: "SSH", big: "412", bigSize: 40, sub: "ms", color: C.ok, bottom: "uboot" }),
  key({ top: "CLIENT", big: "⚓", bigSize: 56, color: C.ok, bottom: "verbunden" }),
];
fs.writeFileSync(process.argv[2] || "preview.html", `<body style="background:#000;margin:20px;display:grid;grid-template-columns:repeat(5,144px);gap:14px">${keys.map((k) => `<img src="${k}" style="border-radius:14px">`).join("")}</body>`);
