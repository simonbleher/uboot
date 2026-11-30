"""Legt die Lizenzhinweise neben den fertigen PyInstaller-Build.

    python collect_licenses.py dist/uboot_client

Erzeugt <ziel>/licenses/ mit
  LICENSE                   Projektlizenz (MIT)
  THIRD_PARTY_NOTICES.md    Übersicht der Fremdkomponenten (aus dem Repo)
  THIRD_PARTY_LICENSES.txt  Lizenztexte aller installierten Python-Pakete
  GPL-2.0.txt, GPL-3.0.txt, LGPL-2.1.txt, LGPL-3.0.txt
                            aus licenses/ im Repo, für FFmpeg/x264/x265 (in
                            PyAV) und pygame, deren Wheels sie nicht mitbringen
  Python-LICENSE.txt, Tcl-Tk-license.terms
                            soweit in der Python-Installation vorhanden

Muss in der Umgebung laufen, aus der gebaut wurde (z. B. der CI-venv), weil
die Paketliste aus den installierten Distributionen kommt.
"""

import re
import shutil
import sys
from importlib import metadata
from pathlib import Path

# Nur Build-Werkzeuge, landen nicht im Programm.
BUILD_ONLY = {
    "pip", "setuptools", "wheel", "packaging", "pyinstaller",
    "pyinstaller-hooks-contrib", "altgraph", "pefile", "pywin32-ctypes",
    "macholib",
}
LIZENZDATEI = re.compile(r"(^|/)(licen[cs]e|copying|notice)[^/]*$", re.I)


def paket_lizenzen():
    teile = ["Lizenztexte der im Programm enthaltenen Python-Pakete\n"]
    dists = sorted(metadata.distributions(), key=lambda d: d.metadata["Name"].lower())
    for d in dists:
        name = d.metadata["Name"]
        if name.lower() in BUILD_ONLY:
            continue
        lizenz = d.metadata.get("License-Expression") or d.metadata.get("License") or ""
        if len(lizenz) > 80 or not lizenz:  # manche Pakete packen den Volltext hier rein
            klass = [c.split("::")[-1].strip() for c in d.metadata.get_all("Classifier") or []
                     if c.startswith("License ::")]
            lizenz = ", ".join(klass) or "siehe Text"
        teile += ["=" * 72, f"{name} {d.version} ({lizenz})", "=" * 72]
        texte = [f for f in d.files or [] if LIZENZDATEI.search(str(f)) and not str(f).endswith(".py")]
        if not texte:
            teile.append("(kein Lizenztext im Paket, siehe THIRD_PARTY_NOTICES.md)")
        for f in texte:
            teile += [f"--- {f.name}", Path(f.locate()).read_text(encoding="utf-8", errors="replace").strip()]
        teile.append("")
    return "\n".join(teile) + "\n"


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    repo = Path(__file__).resolve().parent.parent
    ziel = Path(sys.argv[1]) / "licenses"
    ziel.mkdir(parents=True, exist_ok=True)
    shutil.copy(repo / "LICENSE", ziel / "LICENSE")
    shutil.copy(repo / "THIRD_PARTY_NOTICES.md", ziel / "THIRD_PARTY_NOTICES.md")
    (ziel / "THIRD_PARTY_LICENSES.txt").write_text(paket_lizenzen(), encoding="utf-8")
    for datei in (repo / "licenses").glob("*.txt"):
        shutil.copy(datei, ziel / datei.name)
    # Python und Tcl/Tk: Lizenzdateien der Interpreter-Installation
    # (Windows: <prefix>/LICENSE.txt, tcl/tcl8.6/license.terms;
    #  Linux:   <prefix>/lib/python3.x/LICENSE.txt)
    basis = Path(sys.base_prefix)
    py = next(iter(sorted(basis.glob("LICENSE*.txt")) + sorted(basis.glob("lib/python3*/LICENSE.txt"))), None)
    if py:
        shutil.copy(py, ziel / "Python-LICENSE.txt")
    tcl = next(iter(sorted(basis.glob("tcl/tcl8*/license.terms")) + sorted(basis.glob("lib/tcl8*/license.terms"))), None)
    if tcl:
        shutil.copy(tcl, ziel / "Tcl-Tk-license.terms")
    print(f"Lizenzen nach {ziel} geschrieben")


if __name__ == "__main__":
    main()
