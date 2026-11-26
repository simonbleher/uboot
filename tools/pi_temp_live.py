"""Live-Temperatur des U-Boot-Pi im Browser (läuft nur auf Obelix, nichts auf dem Pi installiert).

Eine SSH-Verbindung liest jede Sekunde Temperatur, Takt, Throttle-Status und Last.
Seite: http://localhost:8077
"""
import json, subprocess, threading, time, collections
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REMOTE = ('while true; do echo "$(date +%s) $(vcgencmd measure_temp | tr -dc 0-9.) '
          '$(vcgencmd get_throttled | cut -d= -f2) $(vcgencmd measure_clock arm | cut -d= -f2) '
          '$(cut -d" " -f1 /proc/loadavg) $(systemctl is-active mediamtx)"; sleep 1; done')
hist = collections.deque(maxlen=900)   # 15 min
state = {"err": None}

def reader():
    while True:
        try:
            p = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=5",
                                  "simon@uboot", REMOTE], stdout=subprocess.PIPE, text=True)
            state["err"] = None
            for line in p.stdout:
                f = line.split()
                if len(f) >= 6:
                    hist.append({"t": int(f[0]), "temp": float(f[1]), "thr": f[2],
                                 "mhz": round(int(f[3]) / 1e6), "load": float(f[4]), "cam": f[5]})
            state["err"] = "SSH-Verbindung beendet, neuer Versuch ..."
        except Exception as e:
            state["err"] = str(e)
        time.sleep(2)

PAGE = r"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>U-Boot Temperatur</title>
<style>
:root{--bg:#0f1720;--fg:#e6edf3;--mut:#8b98a5;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--grid:#26313d}
body{margin:0;background:var(--bg);color:var(--fg);font:16px system-ui,sans-serif;padding:24px}
.big{font-size:88px;font-weight:700;line-height:1}.row{display:flex;gap:32px;flex-wrap:wrap;align-items:flex-end}
.k{color:var(--mut);font-size:13px;text-transform:uppercase;letter-spacing:.05em}.v{font-size:22px}
canvas{width:100%;height:320px;margin-top:24px;background:#131d28;border-radius:8px}
#err{color:var(--bad)}
</style></head><body>
<div class="k">Raspberry Pi · U-Boot · CPU-Temperatur</div>
<div class="row"><div class="big" id="temp">--</div>
<div><div class="k">Drosselung</div><div class="v" id="thr">--</div></div>
<div><div class="k">CPU-Takt</div><div class="v" id="mhz">--</div></div>
<div><div class="k">Last (1 min)</div><div class="v" id="load">--</div></div>
<div><div class="k">Kamera</div><div class="v" id="cam">--</div></div></div>
<div id="err"></div><canvas id="c"></canvas>
<div class="k" style="margin-top:8px">Verlauf seit Start (max. 15 min) · gestrichelt: 80 °C Warnung, 85 °C Drosselgrenze</div>
<script>
const c=document.getElementById('c'),x=c.getContext('2d');
function col(t){return t>=85?'#f85149':t>=80?'#d29922':'#3fb950'}
async function tick(){
 try{const r=await (await fetch('/data')).json();const h=r.hist;
  document.getElementById('err').textContent=r.err||'';
  if(!h.length)return;const l=h[h.length-1];
  const T=document.getElementById('temp');T.textContent=l.temp.toFixed(1)+' °C';T.style.color=col(l.temp);
  const now=(parseInt(l.thr,16)&0xF)!==0;
  document.getElementById('thr').textContent=now?'AKTIV ('+l.thr+')':'nein ('+l.thr+')';
  document.getElementById('thr').style.color=now?'#f85149':'#3fb950';
  document.getElementById('mhz').textContent=l.mhz+' MHz';
  document.getElementById('load').textContent=l.load.toFixed(2);
  document.getElementById('cam').textContent=l.cam==='active'?'an':'aus';
  const W=c.width=c.clientWidth*devicePixelRatio,H=c.height=c.clientHeight*devicePixelRatio;
  const lo=40,hi=90,t1=l.t,sp=Math.max(60,t1-h[0].t),t0=t1-sp,px=t=>(t-t0)/sp*W,py=v=>H-(v-lo)/(hi-lo)*H;
  x.strokeStyle='#26313d';x.fillStyle='#8b98a5';x.font=12*devicePixelRatio+'px system-ui';
  for(let v=lo;v<=hi;v+=10){x.beginPath();x.moveTo(0,py(v));x.lineTo(W,py(v));x.stroke();x.fillText(v+'°',4,py(v)-3)}
  x.setLineDash([6,6]);for(const[v,cl]of[[80,'#d29922'],[85,'#f85149']]){x.strokeStyle=cl;x.beginPath();x.moveTo(0,py(v));x.lineTo(W,py(v));x.stroke()}
  x.setLineDash([]);x.lineWidth=2*devicePixelRatio;x.strokeStyle=col(l.temp);x.beginPath();
  h.forEach((p,i)=>i?x.lineTo(px(p.t),py(p.temp)):x.moveTo(px(p.t),py(p.temp)));x.stroke();
 }catch(e){document.getElementById('err').textContent='Server nicht erreichbar'}}
tick();setInterval(tick,1000);
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/data"):
            body = json.dumps({"hist": list(hist), "err": state["err"]}).encode()
            ctype = "application/json"
        else:
            body, ctype = PAGE.encode(), "text/html; charset=utf-8"
        self.send_response(200); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass

threading.Thread(target=reader, daemon=True).start()
print("http://localhost:8077")
ThreadingHTTPServer(("127.0.0.1", 8077), H).serve_forever()
