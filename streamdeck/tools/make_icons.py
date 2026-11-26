# Erzeugt die statischen PNG-Icons des Plugins (Laufzeit-Bilder kommen als SVG aus plugin.js)
from PIL import Image, ImageDraw, ImageFont
import os
OUT = os.path.join(os.path.dirname(__file__), "..", "de.simonbleher.uboot.sdPlugin", "imgs")
os.makedirs(os.path.join(OUT, "actions"), exist_ok=True)
SYM = "C:/Windows/Fonts/seguisym.ttf"; BOLD = "C:/Windows/Fonts/segoeuib.ttf"
BG = (16, 24, 32, 255)
icons = {
 "temp": ("°C", BOLD, (61, 220, 132)), "status": ("●", SYM, (61, 220, 132)),
 "cam": ("📷", "C:/Windows/Fonts/seguiemj.ttf", None), "video": ("▶", SYM, (31, 111, 235)),
 "client": ("⚓", SYM, (232, 238, 244)), "terminal": (">_", BOLD, (232, 238, 244)),
 "srvrestart": ("⟳", SYM, (255, 197, 61)), "reboot": ("↻", SYM, (255, 197, 61)),
 "shutdown": ("⏻", SYM, (255, 77, 79)),
}
def draw(txt, font, color, size, bg=BG):
    im = Image.new("RGBA", (size, size), bg)
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(font, int(size * 0.55))
    kw = {"embedded_color": True} if color is None else {"fill": color}
    d.text((size / 2, size / 2), txt, font=f, anchor="mm", **kw)
    return im
for name, (t, f, c) in icons.items():
    for s, suf in ((72, ""), (144, "@2x")):
        draw(t, f, c, s).save(os.path.join(OUT, "actions", f"{name}{suf}.png"))
def sub(size):
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0)); d = ImageDraw.Draw(im); k = size / 100
    d.rounded_rectangle([8*k, 38*k, 92*k, 66*k], radius=14*k, fill=(232, 238, 244, 255))
    d.rectangle([40*k, 24*k, 58*k, 40*k], fill=(232, 238, 244, 255))
    d.rectangle([48*k, 12*k, 51*k, 26*k], fill=(232, 238, 244, 255))
    for x in (28, 50, 72): d.ellipse([(x-4)*k, 48*k, (x+4)*k, 56*k], fill=(16, 24, 32, 255))
    return im
for s, suf in ((28, ""), (56, "@2x")): sub(s).save(os.path.join(OUT, f"category{suf}.png"))
for s, suf in ((256, ""), (512, "@2x")):
    im = Image.new("RGBA", (s, s), (31, 111, 235, 255)); im.alpha_composite(sub(s)); im.save(os.path.join(OUT, f"plugin{suf}.png"))
print("ok")
