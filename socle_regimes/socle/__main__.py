"""python -m socle run --date YYYY-MM-DD   (depuis socle_regimes/)"""

from __future__ import annotations

import argparse
import warnings

from . import report, watch
from .run import run


def main() -> None:
    p = argparse.ArgumentParser(prog="socle")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="rapport mensuel")
    r.add_argument("--date", required=True)
    r.add_argument("--scenario", help="quadrant forcé pour un scénario satellite (boom_inflation, ...)")
    v = sub.add_parser("veille", help="veille hebdomadaire (thèses, rééquilibrage, tranches, régime)")
    v.add_argument("--date", required=True)
    v.add_argument("--snapshot", help="relevé IBKR (défaut : data/weekly_snapshot.json)")
    a = p.parse_args()
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    warnings.filterwarnings("ignore", category=FutureWarning)
    if a.cmd == "veille":
        from pathlib import Path
        w = watch.run(a.date, Path(a.snapshot) if a.snapshot else None)
        f = watch.write(w)
        print(f)
        print(watch.render(w))
        return
    o = run(a.date)
    scen = None
    alt = a.scenario
    if alt is None and any(n.startswith("Signal energie fragile") for n in o["notes"]):
        alt = {"bust_inflation": "boom_inflation", "boom_inflation": "bust_inflation",
               "boom_deflation": "bust_deflation", "bust_deflation": "boom_deflation"}[o["regime"].quadrant]
    if alt:
        scen = run(a.date, pocket_override=alt, light=True)
    w = report.write(o, scen)
    print(w["markdown"])
    from .report import dashboard
    quads = {q: (o if q == o["quadrant"] else run(a.date, quadrant_override=q, light=True)) for q in dashboard.QUADS}
    other = "A" if o["mode"] == "B" else "B"           # l'autre mode, pour le sélecteur du tableau de bord
    oa = run(a.date, light=True, mode=other)
    qa = {q: (oa if q == oa["quadrant"] else run(a.date, quadrant_override=q, light=True, mode=other))
          for q in dashboard.QUADS}
    print(dashboard.build(o, quads, w["dir"] / "tableau_de_bord.html", alt=(oa, qa)))


if __name__ == "__main__":
    main()
