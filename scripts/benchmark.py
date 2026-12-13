"""Reproducible synthetic Git benchmark; no network or real repository data."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from git_insights.reports import ReportOptions, build_report
from git_insights.repository import Repository


def create_fixture(path: Path, commits: int, files: int) -> None:
    env={k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run(["git","init","--bare","--quiet",str(path)],env=env,check=True)
    with tempfile.TemporaryFile() as stream:
        for i in range(commits):
            stamp=1704067200+i*3600
            author=i%20
            data=f"fixture revision {i}\n".encode()
            stream.write(f"commit refs/heads/main\ncommitter User {author} <user{author}@example.test> {stamp} +0000\ndata 4\nscan\n".encode())
            stream.write(f"M 100644 inline src/file-{i%files:05d}.txt\ndata {len(data)}\n".encode())
            stream.write(data+b"\n")
        stream.write(b"done\n")
        stream.seek(0)
        subprocess.run(["git","-C",str(path),"fast-import","--quiet"],stdin=stream,
                       stdout=subprocess.DEVNULL,env=env,check=True)
    subprocess.run(["git","-C",str(path),"symbolic-ref","HEAD","refs/heads/main"],env=env,check=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commits",type=int,default=1000)
    parser.add_argument("--files",type=int,default=200)
    parser.add_argument("--repeats",type=int,default=3)
    args=parser.parse_args()
    if not 1<=args.commits<=100000 or not 1<=args.files<=10000 or not 1<=args.repeats<=10:
        parser.error("Fixture size outside supported bounds.")
    with tempfile.TemporaryDirectory(prefix="gi-benchmark-") as directory:
        root=Path(directory)/"fixture.git"
        start=time.perf_counter()
        create_fixture(root,args.commits,args.files)
        fixture_seconds=time.perf_counter()-start
        repo=Repository(root)
        measurements={}
        for command in ("overview","contributors","activity","churn","hotspots"):
            times=[]
            for _ in range(args.repeats):
                start=time.perf_counter()
                report=build_report(repo,ReportOptions(command=command))
                times.append(time.perf_counter()-start)
            result=report["result"]
            if command=="overview" and result["commits"]!=args.commits:
                raise RuntimeError("Fixture commit count mismatch.")
            measurements[command]={"median_seconds":round(statistics.median(times),4),
                                   "max_seconds":round(max(times),4),
                                   "result_bytes":len(json.dumps(report,ensure_ascii=True).encode())}
        print(json.dumps({"commits":args.commits,"files":min(args.commits,args.files),
                          "repeats":args.repeats,"fixture_seconds":round(fixture_seconds,4),
                          "measurements":measurements},indent=2))


if __name__=="__main__":
    main()
