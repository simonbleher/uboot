// Schreibt THIRD_PARTY_NOTICES.txt und LICENSE ins .sdPlugin.
// Enthalten sind alle Laufzeit-Abhängigkeiten aus package-lock.json
// (ohne devDependencies) – genau das, was esbuild in bin/plugin.js bündelt.
import { readFileSync, readdirSync, writeFileSync, copyFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const plugin = join(root, "de.simonbleher.uboot.sdPlugin");
const lock = JSON.parse(readFileSync(join(root, "package-lock.json"), "utf8"));

const teile = [
  "Fremdkomponenten im Stream-Deck-Plugin (gebündelt in bin/plugin.js)\n",
];
for (const [pfad, info] of Object.entries(lock.packages)) {
  if (!pfad || info.dev) continue;
  const dir = join(root, pfad);
  const datei = readdirSync(dir).find((f) => /^(license|licence|copying)/i.test(f));
  if (!datei) throw new Error(`Keine Lizenzdatei in ${pfad}`);
  const name = pfad.replace(/^.*node_modules\//, "");
  teile.push(
    "=".repeat(72),
    `${name} ${info.version} (${info.license})`,
    "=".repeat(72),
    readFileSync(join(dir, datei), "utf8").trim(),
    "",
  );
}
writeFileSync(join(plugin, "THIRD_PARTY_NOTICES.txt"), teile.join("\n") + "\n");

const lizenz = join(root, "..", "LICENSE");
if (existsSync(lizenz)) copyFileSync(lizenz, join(plugin, "LICENSE"));
console.log("THIRD_PARTY_NOTICES.txt + LICENSE geschrieben");
