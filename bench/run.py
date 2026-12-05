"""Fixed benchmark: every release is judged on the same cases, with the same planner, against the previous release.

    python bench/run.py --planner haiku --out bench/out/0.3.0 [--cases todo,books] [--replay]

Writes <out>/<case>.json (result, steps, events, llm calls) and <out>/<case>.spec.js, and prints a table. --replay runs each
exported script in plain Playwright (needs node + @playwright/test in ./bench/pw or the current directory). Compare two
runs with:  python bench/run.py --compare bench/out/0.2.5 bench/out/0.3.0
Pass = the runner says so AND (with --replay) the script replays. Run each side 2-3 times: a planner varies run to run.
Spaced loads: it waits --gap seconds between cases (third-party sites)."""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent


def planner(name):
    if name == "haiku":
        sys.path.insert(0, str(HERE.parents[1] / "tools"))
        from llm_router import claude

        def llm(prompt):
            for _ in range(3):
                try:
                    out = claude(prompt, "haiku")[0]
                    return re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", out.strip())
                except Exception:
                    time.sleep(5)
            raise RuntimeError("planner failed")
        return llm
    raise SystemExit(f"unknown planner {name!r} (haiku)")


def replay(spec, cwd):
    """Run the exported script in plain Playwright. The spec is copied into the project's test folder first
    (Playwright only runs files under its testDir)."""
    import shutil
    d = Path(cwd) / "bench_replay"
    d.mkdir(exist_ok=True)
    f = d / (Path(spec).parent.name + "_" + Path(spec).name)
    shutil.copy(spec, f)
    r = subprocess.run(["npx", "playwright", "test", str(f), "--reporter=line"], cwd=cwd, capture_output=True,
                       text=True, timeout=300)
    Path(spec).with_suffix(".replay.txt").write_text((r.stdout + r.stderr)[-4000:])      # why a replay failed
    return r.returncode == 0


def compare(a, b):
    rows = []
    for f in sorted(Path(a).glob("*.json")):
        g = Path(b) / f.name
        x, y = json.loads(f.read_text()), json.loads(g.read_text()) if g.exists() else {}
        rows.append((f.stem, x.get("pass"), y.get("pass")))
    print(f"{'case':12} {Path(a).name:>10} {Path(b).name:>10}")
    for n, x, y in rows:
        print(f"{n:12} {str(x):>10} {str(y):>10}")
    print("total".ljust(12), sum(bool(r[1]) for r in rows), sum(bool(r[2]) for r in rows), "of", len(rows))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--planner", default="haiku")
    ap.add_argument("--out")
    ap.add_argument("--cases", default="")
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--pw", default=str(HERE), help="folder with node_modules/@playwright/test, to replay scripts in")
    ap.add_argument("--gap", type=float, default=20)
    ap.add_argument("--compare", nargs=2)
    ap.add_argument("--segment", action="store_true", help="TestRunner(segment_heal=True)")
    a = ap.parse_args()
    if a.compare:
        return compare(*a.compare)
    from playwright.sync_api import sync_playwright

    from lite_locator.runner import TestRunner
    urls = json.loads((HERE / "cases.json").read_text())
    names = [c for c in (a.cases.split(",") if a.cases else urls)]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    llm = planner(a.planner)
    for n in names:
        t0, calls = time.time(), {}

        log = []

        def counted(p):
            calls["n"] = calls.get("n", 0) + 1
            kind = "plan" if p.startswith("Convert") else "repair" if p.startswith("A test runner is running") else "other"
            calls[kind] = calls.get(kind, 0) + 1
            r = llm(p)
            log.append(dict(kind=kind, prompt=p, answer=r))
            return r
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            res = TestRunner(counted, base_url=urls[n], segment_heal=a.segment).run(b.new_page(), (HERE / "cases" / f"{n}.txt").read_text())
            b.close()
        spec = out / f"{n}.spec.js"
        spec.write_text(res.spec("bench"))
        ok = bool(res.passed)
        rep = replay(spec.resolve(), a.pw) if (a.replay and ok) else None
        row = dict(case=n, runner_pass=ok, replay=rep, **{"pass": ok and rep is not False}, seconds=round(time.time() - t0),
                   llm_calls=calls.get("n", 0), events=res.events[:12],
                   failed=[(x["step"], x["info"][:160]) for x in res.log if not x["ok"]])
        row["llm_by_kind"] = {k: v for k, v in calls.items() if k != "n"}
        (out / f"{n}.json").write_text(json.dumps(row, indent=1))
        (out / f"{n}.calls.json").write_text(json.dumps(log, indent=1))
        print(f"{n:12} pass={row['pass']} runner={ok} replay={rep} {row['seconds']}s llm={row['llm_calls']} {row['llm_by_kind']}", flush=True)
        time.sleep(a.gap)


if __name__ == "__main__":
    main()
