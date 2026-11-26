# Erzeugt ein Stream-Deck-Profil "U-Boot" (5x3) mit allen Plugin-Tasten.
# Aufruf: python make_profile.py <Zielordner> [DeviceModel] [DeviceUUID] [ZurueckProfilUUID]
import json, os, sys, uuid
out = sys.argv[1]
model = sys.argv[2] if len(sys.argv) > 2 else ""
dev = sys.argv[3] if len(sys.argv) > 3 else ""
back = sys.argv[4] if len(sys.argv) > 4 else ""
P = "de.simonbleher.uboot"
layout = {"0,0": ("status", "Status / Ping"), "1,0": ("temp", "Temperatur"), "2,0": ("cam", "Kamera an/aus"),
          "3,0": ("video", "Video im Browser"), "4,0": ("client", "Client öffnen"), "0,1": ("terminal", "SSH-Terminal"),
          "4,1": ("srvrestart", "Server-Dienst neu starten"), "3,2": ("reboot", "Pi neu starten"), "4,2": ("shutdown", "Pi herunterfahren")}
acts = {}
for pos, (a, name) in layout.items():
    acts[pos] = {"ActionID": str(uuid.uuid4()), "LinkedTitle": True, "Name": name,
                 "Plugin": {"Name": "U-Boot", "UUID": P, "Version": "1.0.0.0"}, "Resources": None, "Settings": {},
                 "State": 0, "States": [{}], "UUID": f"{P}.{a}"}
if back:
    acts["0,2"] = {"ActionID": str(uuid.uuid4()), "LinkedTitle": True, "Name": "Switch Profile",
                   "Plugin": {"Name": "Switch Profile", "UUID": "com.elgato.streamdeck.profile.rotate", "Version": "1.0"},
                   "Resources": None, "Settings": {"DeviceUUID": "", "PageIndex": 1, "ProfileUUID": back.lower()},
                   "State": 0, "States": [{"Title": "Zurück"}], "UUID": "com.elgato.streamdeck.profile.rotate"}
page = str(uuid.uuid4())
empty = str(uuid.uuid4())
prof = os.path.join(out, str(uuid.uuid4()).upper() + ".sdProfile")
for pg, a in ((page, acts), (empty, None)):
    d = os.path.join(prof, "Profiles", pg.upper()); os.makedirs(d, exist_ok=True)
    json.dump({"Controllers": [{"Actions": a, "Type": "Keypad"}], "Icon": "", "Name": ""},
              open(os.path.join(d, "manifest.json"), "w", encoding="utf8"), ensure_ascii=False)
json.dump({"Device": {"Model": model, "UUID": dev}, "Name": "U-Boot",
           "Pages": {"Current": page, "Default": empty, "Pages": [page]}, "Version": "3.0"},
          open(os.path.join(prof, "manifest.json"), "w", encoding="utf8"), ensure_ascii=False)
print(prof)
