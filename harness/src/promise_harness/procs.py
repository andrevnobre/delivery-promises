"""#19/#20: candidate processes and their memory (docs/candidate-interface.md, protocol section 6).

- `Candidate`: reads candidate.json, builds, starts in its own process group with
  {data}, {listen}, {work} and {search} (Phase 6) filled in, waits for /ready, stops (SIGTERM, then SIGKILL).
- `MemorySampler`: in the background, the RSS of the started process and all its
  descendants (ps), plus the memory of the candidate's Docker containers (docker stats),
  summed. Samples are kept with timestamps so any window (build, a W1 run) can be read.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .check import Client

ROOT = Path(__file__).resolve().parents[3]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            total += p.stat().st_size
    return total


@dataclass
class Candidate:
    name: str
    directory: Path
    spec: dict

    @classmethod
    def load(cls, name: str) -> Candidate:
        d = ROOT / "candidates" / name
        return cls(name, d, json.loads((d / "candidate.json").read_text()))

    @property
    def containers(self) -> list[str]:
        return list(self.spec.get("containers", []))

    def build(self, log: Path) -> float:
        t0 = time.perf_counter()
        with log.open("w") as f:
            subprocess.run(self.spec["build"], cwd=self.directory, stdout=f, stderr=subprocess.STDOUT, check=True)
        return time.perf_counter() - t0

    def versions(self) -> dict[str, str]:
        out = {}
        for name, cmd in self.spec.get("versions", {}).items():
            try:
                out[name] = subprocess.run(cmd, cwd=self.directory, capture_output=True, text=True, timeout=60).stdout.strip()
            except (OSError, subprocess.TimeoutExpired) as e:
                out[name] = f"unavailable: {e}"
        return out

    def start(self, data: Path, work: Path, log: Path, search: str | None = None) -> Running:
        if work.exists():
            shutil.rmtree(work)
        work.mkdir(parents=True)
        listen = f"127.0.0.1:{free_port()}"
        fill = {"{data}": str(data.resolve()), "{listen}": listen, "{work}": str(work.resolve())}
        if search:
            fill["{search}"] = search  # the shop's search stand-in (docs/search-protocol.md)
        elif "{search}" in self.spec["start"]:
            raise ValueError(f"{self.directory.name} needs the search stand-in: start it and pass its URL")
        argv = [fill.get(a, a) for a in self.spec["start"]]
        f = log.open("w")
        proc = subprocess.Popen(argv, cwd=self.directory, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
        return Running(self, proc, f"http://{listen}", work, f)


@dataclass
class Running:
    candidate: Candidate
    proc: subprocess.Popen
    url: str
    work: Path
    log_file: object
    started: float = field(default_factory=time.time)

    def wait_ready(self, timeout: float) -> float:
        """Seconds from start until /ready answers 200."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.candidate.name} exited with {self.proc.returncode} before it was ready")
            try:
                c = Client(self.url, timeout=5)
                status, _ = c.request("GET", "/ready")
                c.close()
                if status == 200:
                    return time.time() - self.started
            except OSError:
                pass
            time.sleep(0.1)
        raise TimeoutError(f"{self.candidate.name} not ready after {timeout:.0f} s")

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait()
            except ProcessLookupError:
                pass
        for c in self.candidate.containers:  # interface: containers are gone after the candidate exits
            subprocess.run(["docker", "rm", "-f", c], capture_output=True)
        self.log_file.close()


def tree_rss(root: int) -> int:
    """RSS in bytes of `root` and every descendant."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
    children: dict[int, list[int]] = {}
    rss: dict[int, int] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            pid, ppid, kb = map(int, parts)
            children.setdefault(ppid, []).append(pid)
            rss[pid] = kb * 1024
    total, todo = 0, [root]
    while todo:
        p = todo.pop()
        total += rss.get(p, 0)
        todo += children.get(p, [])
    return total


_UNITS = {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30, "TiB": 2**40, "kB": 10**3, "MB": 10**6, "GB": 10**9}


def docker_memory(names: list[str]) -> int:
    if not names:
        return 0
    out = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}", *names], capture_output=True, text=True
    ).stdout
    total = 0
    for line in out.splitlines():
        m = re.match(r"\S+\s+([\d.]+)\s*([A-Za-z]+)\s*/", line)
        if m:
            total += int(float(m.group(1)) * _UNITS.get(m.group(2), 1))
    return total


class MemorySampler:
    """(time, bytes) samples of a running candidate, every `interval` seconds (Docker every 5 s)."""

    def __init__(self, running: Running, interval: float = 0.5):
        self.running, self.interval = running, interval
        self.samples: list[tuple[float, int]] = []
        self._stop = threading.Event()
        self._docker = 0
        self._threads = [threading.Thread(target=self._ps, daemon=True)]
        if running.candidate.containers:
            self._threads.append(threading.Thread(target=self._dockers, daemon=True))

    def __enter__(self) -> MemorySampler:
        for t in self._threads:
            t.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        for t in self._threads:
            t.join()

    def _ps(self) -> None:
        while not self._stop.is_set():
            self.samples.append((time.time(), tree_rss(self.running.proc.pid) + self._docker))
            self._stop.wait(self.interval)

    def _dockers(self) -> None:
        while not self._stop.is_set():
            self._docker = docker_memory(self.running.candidate.containers)
            self._stop.wait(5)

    def window(self, start: float, end: float) -> list[int]:
        return [b for t, b in self.samples if start <= t <= end]

    @staticmethod
    def summary(values: list[int]) -> dict:
        if not values:
            return {"samples": 0}
        s = sorted(values)
        return {"samples": len(s), "median_gb": round(s[len(s) // 2] / 1e9, 3), "max_gb": round(s[-1] / 1e9, 3)}
