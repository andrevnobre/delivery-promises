"""#18: correctness checker (protocol section 5).

- `check_golden`: the golden cases through the candidate interface (candidate started on
  the golden dataset, see golden.py).
- `check_sample`: the correctness sample of a workload against expected.jsonl (computed
  once by `Expectations`, the oracle's rules at any scale). Exact match: page, tiers,
  prices, total, tier_counts, and error codes.
- `judge_probe`: what a sequence of probe answers during W2/W3 says: when the change
  became visible, and whether any answer was wrong for both the old and the new state.

Every mismatch gets a readable diff: one line per differing field, with its path.
"""

from __future__ import annotations

import http.client
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

MAX_DIFF_LINES = 20


class Client:
    """One keep-alive connection to a candidate."""

    def __init__(self, target: str, timeout: float = 120):
        u = urlsplit(target)
        self.host, self.port, self.timeout = u.hostname, u.port or 80, timeout
        self.conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        data = None if body is None else json.dumps(body).encode()
        for attempt in (1, 2):  # one reconnect if the candidate closed an idle connection
            try:
                self.conn.request(method, path, body=data, headers={"Content-Type": "application/json"})
                resp = self.conn.getresponse()
                raw = resp.read()
                break
            except (http.client.HTTPException, ConnectionError):
                self.conn.close()
                self.conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
                if attempt == 2:
                    raise
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = {"unparseable": raw[:200].decode(errors="replace")}
        return resp.status, parsed

    def listing(self, query: dict) -> tuple[int, object]:
        return self.request("POST", "/listing", query)

    def close(self) -> None:
        self.conn.close()


def diff(expected: object, got: object, path: str = "") -> list[str]:
    """Field-by-field differences, as 'path: expected X, got Y' lines."""
    if isinstance(expected, dict) and isinstance(got, dict):
        out = []
        for k in sorted(set(expected) | set(got), key=str):
            p = f"{path}.{k}" if path else str(k)
            if k not in got:
                out.append(f"{p}: missing (expected {json.dumps(expected[k])})")
            elif k not in expected:
                out.append(f"{p}: unexpected {json.dumps(got[k])}")
            else:
                out += diff(expected[k], got[k], p)
        return out
    if isinstance(expected, list) and isinstance(got, list):
        out = []
        for i in range(max(len(expected), len(got))):
            p = f"{path}[{i}]"
            if i >= len(got):
                out.append(f"{p}: missing (expected {json.dumps(expected[i])})")
            elif i >= len(expected):
                out.append(f"{p}: unexpected {json.dumps(got[i])}")
            else:
                out += diff(expected[i], got[i], p)
        if len(expected) != len(got):
            out.append(f"{path}: length {len(got)}, expected {len(expected)}")
        return out
    if expected != got or type(expected) is not type(got):
        return [f"{path or 'value'}: expected {json.dumps(expected)}, got {json.dumps(got)}"]
    return []


def compare(expect: dict, status: int, body: object) -> list[str]:
    """`expect` is {"status", "body"} or {"status", "item"} (only that SKU's item in the page)."""
    if status != expect["status"]:
        return [f"status: expected {expect['status']}, got {status} {json.dumps(body)[:200]}"]
    if "item" in expect:
        want = expect["item"]
        page = body.get("page", []) if isinstance(body, dict) else []
        mine = [it for it in page if isinstance(it, dict) and it.get("sku") == want["sku"]]
        if len(mine) != 1:
            return [f"page: {want['sku']} appears {len(mine)} times, expected once"]
        return [f"item {want['sku']}.{line}" for line in diff(want, mine[0])]
    return diff(expect["body"], body)


@dataclass
class Report:
    checked: int = 0
    failed: list[dict] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def passed(self) -> bool:
        return self.checked > 0 and not self.failed

    def as_json(self) -> dict:
        return {"checked": self.checked, "failed": len(self.failed), "passed": self.passed,
                "seconds": round(self.seconds, 1), "failures": self.failed}

    def add(self, name: str, query: dict, lines: list[str]) -> None:
        self.checked += 1
        if lines:
            more = len(lines) - MAX_DIFF_LINES
            self.failed.append({"name": name, "query": query, "diff": lines[:MAX_DIFF_LINES] + ([f"... and {more} more"] if more > 0 else [])})


def _posts(c: Client, posts: list[tuple]) -> list[str]:
    """Updates a golden check sends around its query (Phase 7 area events): (path, body) must
    get 202; (path, body, status, error) must get that status and error code."""
    lines = []
    for p in posts:
        path, body = p[0], p[1]
        want_status, want_error = (p[2], p[3]) if len(p) > 2 else (202, None)
        status, resp = c.request("POST", path, body)
        if status != want_status or (want_error and not (isinstance(resp, dict) and resp.get("error") == want_error)):
            lines.append(f"POST {path}: got {status} {resp}, expected {want_status}{' ' + want_error if want_error else ''}")
    return lines


def _ready(c: Client, timeout: float = 30) -> None:
    """Wait for GET /ready: every accepted update is visible (candidate interface)."""
    end = time.time() + timeout
    while time.time() < end:
        status, _ = c.request("GET", "/ready")
        if status == 200:
            return
        time.sleep(0.05)


def check_golden(target: str, checks: list[dict]) -> Report:
    r, c, t0 = Report(), Client(target), time.perf_counter()
    for case in checks:
        lines = _posts(c, case.get("before", []))
        if any(len(p) == 2 for p in case.get("before", [])):
            _ready(c)  # an accepted update must be visible before the query is judged
        status, body = c.listing(case["query"])
        lines += compare(case["expect"], status, body)
        lines += _posts(c, case.get("after", []))
        if case.get("after"):
            _ready(c)
        r.add(case["name"], case["query"], lines)
    c.close()
    r.seconds = time.perf_counter() - t0
    return r


def check_sample(target: str, workloads: Path, limit: int | None = None) -> Report:
    queries = [json.loads(l) for l in (workloads / "correctness.jsonl").read_text().splitlines()]
    expected = {e["id"]: e for e in map(json.loads, (workloads / "expected.jsonl").read_text().splitlines())}
    r, c, t0 = Report(), Client(target), time.perf_counter()
    for q in queries[:limit]:
        e = expected[q["id"]]
        status, body = c.listing(q["query"])
        r.add(f"correctness/{q['id']}", q["query"], compare(e, status, body))
    c.close()
    r.seconds = time.perf_counter() - t0
    return r


@dataclass
class Verdict:
    lag_s: float | None  # first answer equal to `after`, seconds after `sent`; None if never
    wrong: list[str]  # answers that match neither state, or go back to `before` once `after` was seen


def judge_probe(answers: list[tuple[float, dict]], before: dict, after: dict, sent: float, item_of=None) -> Verdict:
    """Probe answers [(time, response body)], in time order, for an update sent at `sent`.

    `item_of` picks what's compared out of a body (default: the whole page). Before the
    change is visible an answer must equal `before`; from the first `after` on, every
    answer must equal `after` (protocol section 5.4).
    """
    pick = item_of or (lambda body: body.get("page") if isinstance(body, dict) else body)
    lag, wrong = None, []
    for t, body in answers:
        got = pick(body)
        if got == after:
            if lag is None:
                lag = t - sent
        elif lag is not None:
            wrong.append(f"t+{t - sent:.3f}s: changed back after the new state was seen: " + "; ".join(diff(after, got)[:3]))
        elif got != before:
            wrong.append(f"t+{t - sent:.3f}s: neither old nor new state: " + "; ".join(diff(after, got)[:3]))
    return Verdict(lag, wrong)


def sku_item(sku: str):
    """`item_of` for W2 probes: the probed SKU's item in the page."""

    def pick(body):
        page = body.get("page", []) if isinstance(body, dict) else []
        return next((it for it in page if isinstance(it, dict) and it.get("sku") == sku), None)

    return pick
