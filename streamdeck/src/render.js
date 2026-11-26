// SVG-Tastenbilder (144x144)
export const C = {
	bg: "#101820",
	ok: "#3ddc84",
	warn: "#ffc53d",
	hot: "#ff8a3d",
	bad: "#ff4d4f",
	dim: "#6b7a89",
	text: "#e8eef4",
	sea: "#1f6feb",
};

export const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

export function key({ top = "", big = "", bigSize = 44, bottom = "", color = C.text, bg = C.bg, border = null, sub = "" }) {
	const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">
<rect width="144" height="144" rx="0" fill="${bg}"/>
${border ? `<rect x="5" y="5" width="134" height="134" rx="16" fill="none" stroke="${border}" stroke-width="6"/>` : ""}
<text x="72" y="32" font-family="Segoe UI, Segoe UI Symbol, Arial" font-size="20" font-weight="600" fill="${C.dim}" text-anchor="middle">${esc(top)}</text>
<text x="72" y="${sub ? 84 : 92}" font-family="Segoe UI, Segoe UI Symbol, Arial" font-size="${bigSize}" font-weight="700" fill="${color}" text-anchor="middle">${esc(big)}</text>
${sub ? `<text x="72" y="110" font-family="Segoe UI, Segoe UI Symbol, Arial" font-size="18" fill="${C.text}" text-anchor="middle">${esc(sub)}</text>` : ""}
<text x="72" y="132" font-family="Segoe UI, Segoe UI Symbol, Arial" font-size="18" font-weight="600" fill="${color}" text-anchor="middle">${esc(bottom)}</text>
</svg>`;
	return "data:image/svg+xml;charset=utf8," + encodeURIComponent(svg);
}

export function tempColor(t) {
	if (t == null) return C.dim;
	if (t < 60) return C.ok;
	if (t < 70) return C.warn;
	if (t < 80) return C.hot;
	return C.bad;
}

export function throttleText(h) {
	if (h & 0x1) return "UNTERSPANNUNG";
	if (h & 0x4) return "GEDROSSELT";
	if (h & 0x8) return "TEMP-LIMIT";
	if (h & 0x2) return "TAKT BEGRENZT";
	return "";
}

export function fmtUptime(s) {
	if (!s) return "";
	const h = Math.floor(s / 3600);
	const m = Math.floor((s % 3600) / 60);
	return h ? `${h}h ${m}m` : `${m} min`;
}

