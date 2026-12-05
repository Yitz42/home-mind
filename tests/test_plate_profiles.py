"""The plate's print profiles (0.71.5): Fine, Standard and Fast pick the right quality preset and settings for each
printer and nozzle, are recognised again from the settings they leave, and a change in the Process sheet reads as
Custom. Runs the page's own profile code in node; skipped without node."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, "home_mind/rootfs/app/homemind/web/plate.html")
SRC = open(PAGE, encoding="utf-8").read()
FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def vals(layer, top=5):
    return {"layer_height": str(layer), "top_shell_layers": str(top), "wall_loops": "2", "sparse_infill_density": "15%"}


# the machines as the slicer's /profiles describes them (Creator 5 Pro from OrcaSlicer 2.5.3's own presets)
def creator(noz, procs, dflt):
    return {"name": f"Flashforge Creator 5 Pro {noz} nozzle", "nozzle": noz, "processes": procs, "default_process": dflt,
            "process_values": {p: vals(float(p.split("mm")[0])) for p in procs}}


C4 = creator(0.4, ["0.12mm Standard @FF C5", "0.20mm Standard @FF C5", "0.24mm Standard @FF C5"], "0.20mm Standard @FF C5")
C6 = creator(0.6, ["0.18mm Standard @FF C5 0.6 nozzle", "0.30mm Standard @FF C5 0.6 nozzle", "0.42mm Standard @FF C5 0.6 nozzle"],
             "0.30mm Standard @FF C5 0.6 nozzle")
C8 = creator(0.8, ["0.32mm Standard @FF C5 0.8 nozzle", "0.48mm Standard @FF C5 0.8 nozzle", "0.4mm Standard @FF C5 0.8 nozzle"],
             "0.4mm Standard @FF C5 0.8 nozzle")
A1P = ["0.08mm Extra Fine @BBL A1", "0.08mm High Quality @BBL A1", "0.12mm Fine @BBL A1", "0.12mm High Quality @BBL A1",
       "0.16mm Optimal @BBL A1", "0.16mm High Quality @BBL A1", "0.20mm Standard @BBL A1", "0.20mm Strength @BBL A1",
       "0.24mm Draft @BBL A1", "0.28mm Extra Draft @BBL A1"]
A1 = {"name": "Bambu Lab A1 0.4 nozzle", "nozzle": 0.4, "processes": A1P, "default_process": "0.20mm Standard @BBL A1",
      "process_values": {p: vals(float(p.split("mm")[0]), 3 if "Draft" in p else 5) for p in A1P}}
ONE = creator(0.4, ["0.20mm Standard @FF C5"], "0.20mm Standard @FF C5")


def run(machine, steps):
    """steps: a list of JS expressions run in turn against the page's profile code; returns each one's value."""
    block = re.search(r"(// Print profiles \(0\.71\.5\).*?)\nfunction profileHTML", SRC, re.S).group(1)
    js = ("const M = " + json.dumps(machine) + ";\n"
          "const SET = { machine: M.name, process: M.default_process, extra: {}, infill: '', supports: false };\n"
          "const mach = () => M; let saved = 0; const saveSettings = () => { saved++; };\n"
          + block + "\n"
          "const out = [];\n"
          + "".join(f"out.push((() => {{ return {s}; }})());\n" for s in steps)
          + "process.stdout.write(JSON.stringify(out));\n")
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "p.js")
        open(f, "w").write(js)
        r = subprocess.run(["node", f], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    return json.loads(r.stdout)


def main():
    if not shutil.which("node"):
        print("skipped: no node")
        return 0
    states = ["profileState('fine')", "profileState('standard')", "profileState('fast')"]

    fine, std, fast = run(C4, states)
    check("Creator 0.4: Standard is the printer's own default, unchanged", std == {"process": "0.20mm Standard @FF C5", "extra": {}, "infill": ""}, std)
    check("Creator 0.4: Fine is the 0.12 mm preset", fine == {"process": "0.12mm Standard @FF C5", "extra": {}, "infill": ""}, fine)
    check("Creator 0.4: Fast is the 0.24 mm preset at 0.28 mm layers, 4 top layers, 10% infill",
          fast == {"process": "0.24mm Standard @FF C5", "extra": {"layer_height": "0.28", "top_shell_layers": "4"}, "infill": "10"}, fast)

    fine, std, fast = run(C6, states)
    check("Creator 0.6: Fine 0.18, Standard 0.30, Fast the 0.42 preset with no layer change",
          fine["process"].startswith("0.18") and std["process"].startswith("0.30") and fast["process"].startswith("0.42")
          and "layer_height" not in fast["extra"], (fine, std, fast))
    fine, std, fast = run(C8, states)
    check("Creator 0.8: Fine 0.32, Standard 0.4, Fast the 0.48 preset raised to 0.56 mm",
          fine["process"].startswith("0.32") and std["process"].startswith("0.4mm") and fast["process"].startswith("0.48")
          and fast["extra"].get("layer_height") == "0.56", (fine, std, fast))

    fine, std, fast = run(A1, states)
    check("A1: Fine is 0.12 mm Fine, not the slower High Quality", fine["process"] == "0.12mm Fine @BBL A1", fine)
    check("A1: Fast is 0.28 mm Extra Draft with no layer change and its own 3 top layers",
          fast == {"process": "0.28mm Extra Draft @BBL A1", "extra": {}, "infill": "10"}, fast)

    r = run(C4, ["profileOf()", "applyProfile('fast')", "profileOf()", "SET.infill",
                 "(SET.extra.wall_loops = '3', profileOf())", "applyProfile('fine')", "profileOf()", "SET.process",
                 "applyProfile('standard')", "profileOf()", "JSON.stringify(SET.extra)",
                 "(SET.infill = '20', profileOf())", "(SET.infill = '', SET.process = '0.24mm Standard @FF C5', profileOf())"])
    check("a fresh plate reads as Standard", r[0] == "standard", r)
    check("picking Fast reads back as Fast, with 10% infill", r[1] is True and r[2] == "fast" and r[3] == "10", r)
    check("a change in the Process sheet reads as Custom", r[4] == "", r)
    check("picking Fine then reads as Fine, on the 0.12 mm preset", r[6] == "fine" and r[7] == "0.12mm Standard @FF C5", r)
    check("Standard clears every change", r[9] == "standard" and r[10] == "{}", r)
    check("a different infill or preset is Custom", r[11] == "" and r[12] == "", r)

    r = run(ONE, ["profileState('fine')", "profileState('standard') && profileState('standard').process"])
    check("a printer with one preset has no separate Fine", r[0] is None and r[1] == "0.20mm Standard @FF C5", r)

    print("\nall passed" if not FAILS else f"\n{len(FAILS)} failed: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
