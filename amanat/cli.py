from __future__ import annotations

import argparse
from pathlib import Path


def main(argv=None):
    p = argparse.ArgumentParser(prog="amanat", description="Private mule-account warnings between banks")
    p.add_argument("--data", type=Path, default=Path("data"))
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="simulate five banks, detect mules privately, open the dashboard")
    d.add_argument("--port", type=int, default=8000)
    d.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 only inside a container")
    d.add_argument("--export", type=Path, help="write the dashboard to one HTML file and stop")
    b = sub.add_parser("benchmark", help="compare banks alone, cooperating, and pooled")
    b.add_argument("--seeds", type=int, nargs="+", default=[11])
    b.add_argument("--santander", type=Path, nargs=2, metavar=("PERIOD0", "PERIOD1"))
    args = p.parse_args(argv)

    if args.cmd == "benchmark":
        from . import detect, external, sim
        worlds = ([("santander", external.load_santander(args.santander))] if args.santander
                  else ((f"seed {s}", sim.build(seed=s)) for s in args.seeds))
        for name, world in worlds:
            print(name)
            for scope, r in detect.run(world)["results"].items():
                print(f"  {scope:8} caught {r['caught']}/{r['mules']} ({r['recall']:.1%}), "
                      f"wrongly flagged {r['false_flags']} of {r['innocent']:,}")
        return
    from . import service
    if not (args.data / "flags.json").exists():
        print("simulating five banks and running private detection; this takes a few minutes the first time")
        service.prepare(args.data)
    if args.export:
        args.export.write_text(service.page(service.Service(args.data).state(), live=False), encoding="utf-8")
        print("wrote", args.export)
        return
    import uvicorn

    from .api import create_app
    app = create_app(args.data)
    print(f"dashboard: http://127.0.0.1:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
