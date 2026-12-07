"""Measure complete CLI subprocesses, including child RSS and file transfer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time

import psutil

from validate_ply_outputs import compare


def measure(cmd, env, log):
    start = time.perf_counter()
    peak = 0
    with log.open("w") as stream:
        with subprocess.Popen(cmd, stdout=stream, stderr=subprocess.STDOUT, env=env) as child:
            process = psutil.Process(child.pid)
            while child.poll() is None:
                try:
                    rss = sum(p.memory_info().rss for p in [process, *process.children(recursive=True)])
                    peak = max(peak, rss)
                except psutil.NoSuchProcess:
                    pass
                time.sleep(.01)
            if child.returncode:
                raise RuntimeError(log.read_text())
    seconds = time.perf_counter()-start
    stages = [line for line in log.read_text().splitlines() if line.startswith("[TIME]")]
    return dict(wall_seconds=seconds, peak_rss_mib=peak/2**20, stages=stages)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesh", type=Path)
    parser.add_argument("--baseline-root", type=Path, required=True, help="Unmodified v1.x source checkout")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--grid", type=float, default=30)
    parser.add_argument("--res", type=float, default=3)
    parser.add_argument("--batch", type=int, default=64)
    parser.add_argument("--tube-radius", type=float, default=.01)
    parser.add_argument("--threads", type=int, default=4)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    results={}
    with tempfile.TemporaryDirectory() as tmp:
        directory=Path(tmp)
        for mode in ("edge","tube"):
            results[mode]={}
            for engine in ("v1-embree","v1-trimesh","embree","trimesh","rust-1",f"rust-{args.threads}"):
                baseline=engine.startswith("v1-")
                src=(args.baseline_root if baseline else root)/"src"
                env=dict(os.environ, PYTHONPATH=str(src.resolve()))
                output=directory/f"{engine}-{mode}.ply"
                command=[sys.executable,"-m","mkgraticule_planet"]
                if engine=="v1-trimesh":
                    # Exercise the unmodified v1 fallback in the same environment.
                    command=[sys.executable,"-c","import sys,runpy; sys.modules['trimesh.ray.ray_pyembree']=None; runpy.run_module('mkgraticule_planet',run_name='__main__')"]
                opts=["-mesh",str(args.mesh),"-g",str(args.grid),str(args.grid),"-r",str(args.res),str(args.res),
                      "-ofrac",".001","-rbatch",str(args.batch),"-rslow"]
                if not baseline:
                    opts+=["--ray-engine",engine.split("-")[0]]
                if engine.startswith("rust"):
                    env["MKGRATICULE_RUST_THREADS"]=engine.split("-")[1]
                if mode=="tube":
                    opts+=["-trad",str(args.tube_radius)]
                log=directory/"run.log"
                runs=[measure(command+opts+[str(output)],env,log) for _ in range(args.repeats)]
                text=log.read_text()
                if engine=="v1-embree" and "Using Embree ray intersector" not in text:
                    raise RuntimeError("Baseline requires an available Embree engine")
                if engine=="v1-trimesh" and "Falling back" not in text:
                    raise RuntimeError("Baseline did not use the trimesh fallback")
                comparisons={}
                refs=["v1-embree"]
                if not baseline:
                    refs+=["v1-trimesh"]
                if engine.startswith("rust"):
                    refs+=["embree","trimesh"]
                for ref in refs:
                    comparisons[ref]=compare(directory/f"{ref}-{mode}.ply",output)
                results[mode][engine]=dict(runs=runs, median_seconds=statistics.median(r["wall_seconds"] for r in runs),
                                           validation=comparisons)
                print(mode,engine,results[mode][engine]["median_seconds"],flush=True)
    record=dict(mesh=args.mesh.name, mesh_sha256=hashlib.sha256(args.mesh.read_bytes()).hexdigest(),
                system=platform.platform(), python=platform.python_version(), logical_cpus=os.cpu_count(),
                ram_bytes=psutil.virtual_memory().total, grid=args.grid, resolution=args.res, offset_fraction=.001,
                threads=args.threads, batch=args.batch, tube_radius=args.tube_radius, results=results)
    args.output.write_text(json.dumps(record,indent=2)+"\n")
