// U-Boot Stream-Deck-Plugin
// Alles läuft über SSH (Key-Auth) zum Pi. Der Steuer-Server (TCP 8765) wird
// bewusst NICHT angefasst, weil er nur einen Client gleichzeitig erlaubt.
import streamDeck, { SingletonAction } from "@elgato/streamdeck";
import { execFile, spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";

const PID = "de.simonbleher.uboot";
const DEFAULTS = { host: "auto", user: "simon", interval: 5, clientPath: "" };
const AUTO_HOSTS = ["192.168.1.20", "uboot", "uboot.local", "192.168.222.110"];
const FALLBACK_CLIENT = path.join(os.homedir(), "projects", "privat", "uboot", "dist", "uboot_client", "uboot_client.exe");
const SSH_EXE = fs.existsSync("C:\\Windows\\System32\\OpenSSH\\ssh.exe")
	? "C:\\Windows\\System32\\OpenSSH\\ssh.exe"
	: "ssh";

const log = streamDeck.logger;
let cfg = { ...DEFAULTS };

// ---------------------------------------------------------------- Status
const status = {
	online: false, // Pi per SSH erreichbar und Abfrage ok
	host: null, // aufgelöster Host
	temp: null,
	throttled: 0,
	cam: "?",
	srv: "?",
	clients: 0,
	uptime: 0,
	load: null,
	error: "",
	updated: 0,
};

function tcpProbe(host, port, timeout = 1200) {
	return new Promise((resolve) => {
		const s = net.connect({ host, port });
		const done = (ok) => {
			s.destroy();
			resolve(ok);
		};
		s.setTimeout(timeout, () => done(false));
		s.once("connect", () => done(true));
		s.once("error", () => done(false));
	});
}

async function resolveHost() {
	const want = (cfg.host || "auto").trim();
	if (want && want.toLowerCase() !== "auto") return want;
	if (status.host && (await tcpProbe(status.host, 22))) return status.host;
	const results = await Promise.all(AUTO_HOSTS.map((h) => tcpProbe(h, 22, 1500)));
	const i = results.findIndex(Boolean);
	return i >= 0 ? AUTO_HOSTS[i] : null;
}

function ssh(host, cmd, timeout = 10000) {
	return new Promise((resolve) => {
		const args = [
			"-o", "BatchMode=yes",
			"-o", "ConnectTimeout=4",
			"-o", "StrictHostKeyChecking=accept-new",
			`${cfg.user || "simon"}@${host}`,
			cmd,
		];
		execFile(SSH_EXE, args, { timeout, windowsHide: true }, (err, stdout, stderr) => {
			resolve({ ok: !err, code: err?.code ?? 0, out: String(stdout), err: String(stderr).trim() });
		});
	});
}

const POLL_CMD = [
	"echo T=$(vcgencmd measure_temp | tr -dc 0-9.)",
	"echo H=$(vcgencmd get_throttled | cut -d= -f2)",
	"echo CAM=$(systemctl is-active mediamtx)",
	"echo SRV=$(systemctl is-active uboot)",
	"echo CLI=$(ss -Htn state established sport = :8765 | wc -l)",
	"echo UP=$(cut -d. -f1 /proc/uptime)",
	"echo LOAD=$(cut -d' ' -f1 /proc/loadavg)",
].join("; ");

let polling = false;
let lastOnline = null;
async function poll() {
	if (polling) return;
	polling = true;
	try {
		const host = await resolveHost();
		if (!host) {
			Object.assign(status, { online: false, error: "kein Host erreichbar" });
			return;
		}
		status.host = host;
		const r = await ssh(host, POLL_CMD, 8000);
		if (!r.ok) {
			Object.assign(status, { online: false, error: r.err.split("\n").pop() || "SSH-Fehler" });
			log.warn(`poll ssh fehlgeschlagen: ${r.err}`);
			return;
		}
		const kv = Object.fromEntries(
			r.out.split(/\r?\n/).filter((l) => l.includes("=")).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1).trim()]),
		);
		Object.assign(status, {
			online: true,
			error: "",
			temp: kv.T ? parseFloat(kv.T) : null,
			throttled: kv.H ? parseInt(kv.H, 16) : 0,
			cam: kv.CAM || "?",
			srv: kv.SRV || "?",
			clients: parseInt(kv.CLI || "0", 10) || 0,
			uptime: parseInt(kv.UP || "0", 10) || 0,
			load: kv.LOAD ? parseFloat(kv.LOAD) : null,
			updated: Date.now(),
		});
	} finally {
		if (status.online !== lastOnline) log.info(`Pi ${status.online ? "online über " + status.host + ", " + status.temp + "°C, Kamera " + status.cam : "offline: " + status.error}`);
		lastOnline = status.online;
		polling = false;
		renderAll();
	}
}

let timer = null;
function restartTimer() {
	clearInterval(timer);
	const sec = Math.max(2, Math.min(120, Number(cfg.interval) || DEFAULTS.interval));
	timer = setInterval(() => {
		if (anyVisible()) poll();
	}, sec * 1000);
}

// ---------------------------------------------------------------- Rendering
import { C, key, tempColor, throttleText, fmtUptime } from "./render.js";

const offlineKey = (top) => key({ top, big: "OFF", color: C.bad, bottom: "offline" });
const transient = new Map(); // action.id -> {image, until}

function setKey(action, image) {
	action.setTitle("");
	const t = transient.get(action.id);
	if (t && t.until > Date.now()) return;
	action.setImage(image);
}

function flash(action, image, ms = 2500) {
	transient.set(action.id, { until: Date.now() + ms });
	action.setTitle("");
	action.setImage(image);
	setTimeout(() => {
		transient.delete(action.id);
		renderAll();
	}, ms + 50);
}

const actionsList = [];
function anyVisible() {
	return actionsList.some((a) => [...a.actions].length > 0);
}
function renderAll() {
	for (const a of actionsList) for (const inst of a.actions) a.render(inst);
}

// ---------------------------------------------------------------- Basis-Action
class Base extends SingletonAction {
	constructor(id) {
		super();
		this.manifestId = `${PID}.${id}`;
		actionsList.push(this);
	}
	onWillAppear(ev) {
		log.info(`Taste sichtbar: ${this.manifestId}`);
		this.render(ev.action);
		if (!status.updated || Date.now() - status.updated > 3000) poll();
	}
	onKeyUp() {}
	onWillDisappear() {}
	render() {}
	async onSendToPlugin(ev) {
		if (ev.payload?.cmd === "test") {
			const host = await resolveHost();
			let msg;
			if (!host) msg = "Kein Host erreichbar (Port 22).";
			else {
				const r = await ssh(host, "hostname; vcgencmd measure_temp", 8000);
				msg = r.ok ? `OK: ${host} → ${r.out.trim().replace(/\r?\n/g, ", ")}` : `SSH-Fehler bei ${host}: ${r.err}`;
			}
			await streamDeck.ui.sendToPropertyInspector({ testResult: msg });
			poll();
		}
	}
}

// Temperatur
class TempAction extends Base {
	constructor() { super("temp"); }
	render(a) {
		if (!status.online) return setKey(a, offlineKey("TEMP"));
		const t = status.temp;
		const thr = throttleText(status.throttled);
		setKey(a, key({
			top: "TEMP",
			big: t == null ? "?" : `${t.toFixed(1)}°`,
			bigSize: 42,
			color: tempColor(t),
			bottom: thr || (status.load != null ? `Last ${status.load.toFixed(2)}` : ""),
			border: thr ? C.bad : null,
		}));
	}
	onKeyDown() { poll(); }
}

// Status / Ping
class StatusAction extends Base {
	constructor() { super("status"); }
	render(a) {
		if (!status.online) {
			return setKey(a, key({ top: "U-BOOT", big: "OFF", color: C.bad, bottom: "offline", border: C.bad }));
		}
		const srvOk = status.srv === "active";
		setKey(a, key({
			top: "U-BOOT",
			big: srvOk ? "ONLINE" : "SRV ✗",
			bigSize: srvOk ? 30 : 34,
			color: srvOk ? C.ok : C.warn,
			sub: shortHost(status.host),
			bottom: status.clients > 0 ? "● Client verb." : fmtUptime(status.uptime),
		}));
	}
	async onKeyDown(ev) {
		const t0 = Date.now();
		await poll();
		if (status.online) {
			flash(ev.action, key({ top: "SSH", big: `${Date.now() - t0}`, bigSize: 40, sub: "ms", color: C.ok, bottom: shortHost(status.host) }), 2000);
		} else ev.action.showAlert();
	}
}

function shortHost(h) {
	return h ? (h.length > 15 ? h.slice(0, 14) + "…" : h) : "";
}

// Kamera an/aus
class CamAction extends Base {
	constructor() { super("cam"); }
	render(a) {
		if (!status.online) return setKey(a, offlineKey("KAMERA"));
		const on = status.cam === "active";
		setKey(a, key({
			top: "KAMERA",
			big: on ? "AN" : "AUS",
			color: on ? C.ok : C.dim,
			bottom: on ? "läuft" : status.cam === "inactive" ? "gestoppt" : status.cam,
			border: on ? C.ok : null,
		}));
	}
	async onKeyDown(ev) {
		if (!status.online) return ev.action.showAlert();
		const on = status.cam === "active";
		flash(ev.action, key({ top: "KAMERA", big: "…", color: C.warn, bottom: on ? "stoppe" : "starte" }), 8000);
		const r = await ssh(status.host, `sudo -n systemctl ${on ? "stop" : "start"} mediamtx`, 15000);
		transient.delete(ev.action.id);
		if (r.ok) ev.action.showOk();
		else {
			log.error(`cam toggle: ${r.err}`);
			ev.action.showAlert();
		}
		await poll();
	}
}

// Video im Browser
class VideoAction extends Base {
	constructor() { super("video"); }
	render(a) {
		const on = status.online && status.cam === "active";
		setKey(a, key({
			top: "VIDEO",
			big: "▶",
			bigSize: 56,
			color: on ? C.sea : C.dim,
			bottom: !status.online ? "offline" : on ? "Browser" : "Kamera aus",
		}));
	}
	async onKeyDown(ev) {
		const host = status.host || (await resolveHost());
		if (!host) return ev.action.showAlert();
		await streamDeck.system.openUrl(`http://${host}:8889/cam`);
	}
}

// Client öffnen
class ClientAction extends Base {
	constructor() { super("client"); }
	render(a) {
		const connected = status.online && status.clients > 0;
		setKey(a, key({
			top: "CLIENT",
			big: "⚓",
			bigSize: 56,
			color: connected ? C.ok : C.text,
			bottom: connected ? "verbunden" : "öffnen",
		}));
	}
	onKeyDown(ev) {
		const exe = (cfg.clientPath || "").trim() || FALLBACK_CLIENT;
		if (!fs.existsSync(exe)) {
			log.error(`Client nicht gefunden: ${exe}`);
			flash(ev.action, key({ top: "CLIENT", big: "?", color: C.bad, bottom: "Pfad setzen" }));
			return;
		}
		const args = [];
		const want = (cfg.host || "auto").trim();
		if (want && want.toLowerCase() !== "auto") args.push(want);
		const p = spawn(exe, args, { cwd: path.dirname(exe), detached: true, stdio: "ignore" });
		p.on("error", (e) => log.error(`Client-Start: ${e}`));
		p.unref();
		ev.action.showOk();
	}
}

// SSH-Terminal
class TerminalAction extends Base {
	constructor() { super("terminal"); }
	render(a) {
		setKey(a, key({ top: "SSH", big: ">_", bigSize: 50, color: status.online ? C.text : C.dim, bottom: status.online ? "Terminal" : "offline" }));
	}
	async onKeyDown(ev) {
		const host = status.host || (await resolveHost());
		if (!host) return ev.action.showAlert();
		const target = `${cfg.user || "simon"}@${host}`;
		const p = spawn("cmd.exe", ["/c", "start", "U-Boot SSH", SSH_EXE, target], { detached: true, stdio: "ignore", windowsHide: true });
		p.unref();
	}
}

// Gefährliche Aktionen: zweimal drücken
class ConfirmAction extends Base {
	constructor(id, label, cmd, color) {
		super(id);
		this.label = label;
		this.cmd = cmd;
		this.color = color;
		this.armed = new Map();
	}
	render(a) {
		if (this.armed.has(a.id)) {
			return a.setImage(key({ top: this.label, big: "SICHER?", bigSize: 30, color: C.text, bg: "#8b1a1a", bottom: "nochmal!", border: C.bad }));
		}
		setKey(a, key({ top: this.label.split(" ")[0], big: this.icon, bigSize: 50, color: status.online ? this.color : C.dim, bottom: this.label.split(" ").slice(1).join(" ") || this.label }));
	}
	async onKeyDown(ev) {
		const a = ev.action;
		if (!this.armed.has(a.id)) {
			if (!status.online) return a.showAlert();
			const t = setTimeout(() => {
				this.armed.delete(a.id);
				this.render(a);
			}, 4000);
			this.armed.set(a.id, t);
			this.render(a);
			return;
		}
		clearTimeout(this.armed.get(a.id));
		this.armed.delete(a.id);
		flash(a, key({ top: this.label, big: "…", color: C.warn, bottom: "sende" }), 8000);
		log.warn(`Ausführen: ${this.cmd} auf ${status.host}`);
		const r = await ssh(status.host, this.cmd, 15000);
		transient.delete(a.id);
		// reboot/poweroff reißen die SSH-Verbindung oft ab -> Exitcode 255 ist dann ok
		if (r.ok || r.code === 255) {
			a.showOk();
		} else {
			log.error(`${this.cmd}: ${r.err}`);
			a.showAlert();
		}
		setTimeout(poll, 3000);
	}
}

class RebootAction extends ConfirmAction {
	constructor() { super("reboot", "PI NEUSTART", "sudo -n systemctl reboot", C.warn); this.icon = "↻"; }
}
class ShutdownAction extends ConfirmAction {
	constructor() { super("shutdown", "PI AUS", "sudo -n systemctl poweroff", C.bad); this.icon = "⏻"; }
}
class ServerRestartAction extends ConfirmAction {
	constructor() { super("srvrestart", "SERVER NEUSTART", "sudo -n systemctl restart uboot", C.warn); this.icon = "⟳"; }
}

// ---------------------------------------------------------------- Start
for (const A of [TempAction, StatusAction, CamAction, VideoAction, ClientAction, TerminalAction, RebootAction, ShutdownAction, ServerRestartAction]) {
	streamDeck.actions.registerAction(new A());
}

streamDeck.settings.onDidReceiveGlobalSettings((ev) => {
	const old = cfg.host;
	cfg = { ...DEFAULTS, ...ev.settings };
	if (cfg.host !== old) status.host = null;
	restartTimer();
	poll();
});

streamDeck.system.onSystemDidWakeUp(() => poll());

await streamDeck.connect();
try {
	cfg = { ...DEFAULTS, ...(await streamDeck.settings.getGlobalSettings()) };
} catch (e) {
	log.warn(`globale Einstellungen: ${e}`);
}
restartTimer();
poll();
