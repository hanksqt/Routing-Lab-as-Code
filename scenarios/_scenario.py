"""Shared plumbing for the failover scenarios.

Every scenario follows the same shape: capture a healthy baseline, inject
exactly one fault, poll until the network reconverges while timing it, restore
what it broke, then prove the lab healed. Restoration runs in a finally block,
because a scenario that fails half way through must not leave the lab broken
for whichever scenario runs next.

Exit codes match verify.py: 0 healed and every assertion held, 1 an assertion
failed, 2 the lab was not usable to begin with, 130 interrupted.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "verify"))

import frrjson  # noqa: E402
import verify as verify_mod  # noqa: E402

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_CANNOT_START = 2
EXIT_INTERRUPTED = 130

DEFAULT_LAB = frrjson.DEFAULT_LAB


# ---------------------------------------------------------------------------
# fault injection
# ---------------------------------------------------------------------------

def _exec(node, argv, lab, timeout=20):
    return subprocess.run(
        ["docker", "exec", frrjson.container_name(node, lab)] + argv,
        capture_output=True, text=True, timeout=timeout,
    )


def link_set(node: str, iface: str, state: str, lab: str = DEFAULT_LAB) -> None:
    out = _exec(node, ["ip", "link", "set", iface, state], lab)
    if out.returncode != 0:
        raise RuntimeError(f"{node}: ip link set {iface} {state}: {out.stderr.strip()}")


def node_stop(node: str, lab: str = DEFAULT_LAB) -> None:
    out = subprocess.run(["docker", "stop", "-t", "2", frrjson.container_name(node, lab)],
                         capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError(f"stop {node}: {out.stderr.strip()}")


def node_start(node: str, lab: str = DEFAULT_LAB) -> None:
    out = subprocess.run(["docker", "start", frrjson.container_name(node, lab)],
                         capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError(f"start {node}: {out.stderr.strip()}")


# ---------------------------------------------------------------------------
# small readers used by more than one scenario
# ---------------------------------------------------------------------------

def bgp_peers(node: str, lab: str = DEFAULT_LAB) -> dict:
    d = frrjson.show(node, "show ip bgp summary", lab)
    return (d.get("ipv4Unicast") or d).get("peers", {})


def established_count(node: str, lab: str = DEFAULT_LAB) -> int:
    return sum(1 for p in bgp_peers(node, lab).values() if p.get("state") == "Established")


def session_uptimes(node: str, lab: str = DEFAULT_LAB) -> dict:
    """Map peer -> how long the session has been Established, in milliseconds.

    Comparing uptime across a fault is a far stronger claim than "the session
    is up again": a session that dropped and re-formed restarts its uptime near
    zero, so uptime that only ever increases proves the session never reset.

    Deliberately not peerUptimeEstablishedEpoch. FRR derives that field as
    (now - uptime) with second granularity rather than storing a timestamp, so
    it drifts by a second on a completely stable session and cannot be compared
    for equality. peerUptimeMsec is monotonic.
    """
    return {
        peer: info.get("peerUptimeMsec", 0)
        for peer, info in bgp_peers(node, lab).items()
        if info.get("state") == "Established"
    }


def best_path(node: str, prefix: str, lab: str = DEFAULT_LAB) -> dict | None:
    d = frrjson.show(node, f"show ip bgp {prefix}", lab)
    for p in d.get("paths") or []:
        if (p.get("bestpath") or {}).get("overall"):
            return p
    return None


def best_nexthop(node: str, prefix: str, lab: str = DEFAULT_LAB) -> str | None:
    p = best_path(node, prefix, lab)
    if not p:
        return None
    for hop in p.get("nexthops") or []:
        if hop.get("ip"):
            return hop["ip"]
    return None


def cluster_ids(node: str, prefix: str, lab: str = DEFAULT_LAB) -> list:
    d = frrjson.show(node, f"show ip bgp {prefix}", lab)
    out = []
    for p in d.get("paths") or []:
        cl = p.get("clusterList") or {}
        out += cl.get("list", []) if isinstance(cl, dict) else list(cl)
    return sorted(set(out))


def has_prefix(node: str, prefix: str, lab: str = DEFAULT_LAB) -> bool:
    try:
        return bool((frrjson.show(node, f"show ip bgp {prefix}", lab).get("paths")) or [])
    except Exception:
        return False


# ---------------------------------------------------------------------------
# scenario driver
# ---------------------------------------------------------------------------

class Scenario:
    def __init__(self, name: str, headline: str, lab: str = DEFAULT_LAB):
        self.name = name
        self.headline = headline
        self.lab = lab
        self.results: list[tuple[str, bool, str]] = []
        self.timings: list[tuple[str, float]] = []

    # -- output -------------------------------------------------------------
    def banner(self):
        print("=" * 78)
        print(self.name)
        print(self.headline)
        print("=" * 78)

    def step(self, msg: str):
        print(f"\n>> {msg}")

    def record(self, label: str, passed: bool, detail: str = ""):
        self.results.append((label, passed, detail))
        print(f"   {'PASS' if passed else 'FAIL'}  {label}" + (f"  --  {detail}" if detail else ""))
        return passed

    def timing(self, label: str, seconds: float):
        self.timings.append((label, seconds))
        print(f"   TIME  {label}: {seconds:.1f}s")

    # -- polling ------------------------------------------------------------
    def poll_until(self, predicate, timeout: int = 90, interval: float = 0.5, since: float | None = None):
        """Poll a predicate, returning (satisfied, elapsed_seconds).

        Sampled rather than slept-through so the reported reconvergence time
        reflects when the network actually recovered, not when we happened to
        look at it.

        Pass `since` (a time.time() taken immediately before injecting the
        fault) to measure from the fault itself. Without it the clock starts
        after the injecting command returns, which flatters the result by
        hiding however long that command took.
        """
        start = since if since is not None else time.time()
        while time.time() - start < timeout:
            try:
                if predicate():
                    return True, time.time() - start
            except Exception:
                pass
            time.sleep(interval)
        return False, time.time() - start

    def sample_for(self, seconds: float, observer, interval: float = 0.25):
        """Call observer() repeatedly for a fixed window, returning every sample.

        Used when a fault is repaired faster than it can be observed. Scenario 1
        reroutes in a fraction of a second because both paths are already
        installed, so "the sessions stayed up" needs a deliberate observation
        window behind it rather than a single lucky sample.
        """
        start = time.time()
        samples = []
        while time.time() - start < seconds:
            try:
                samples.append(observer())
            except Exception as exc:
                samples.append(exc)
            time.sleep(interval)
        return samples

    def sample_while(self, predicate, observer, timeout: int = 90, interval: float = 0.5):
        """Poll `predicate` while calling `observer()` on every sample.

        Used to prove something stayed true for the whole duration of a fault
        rather than merely being true again once it was over.
        """
        start = time.time()
        observations = []
        satisfied = False
        while time.time() - start < timeout:
            try:
                observations.append(observer())
            except Exception as exc:
                observations.append(exc)
            try:
                if predicate():
                    satisfied = True
                    break
            except Exception:
                pass
            time.sleep(interval)
        return satisfied, time.time() - start, observations

    # -- final verification -------------------------------------------------
    def verify_healed(self, timeout: int = 120):
        self.step("Verifying the lab healed (full check suite)")
        ok, elapsed = self.poll_until(
            lambda: all(r.passed for r in verify_mod.control_plane_checks(self.lab)),
            timeout=timeout, interval=2,
        )
        self.timing("time to heal after restore", elapsed)
        if not ok:
            failed = [r for r in verify_mod.control_plane_checks(self.lab) if not r.passed]
            detail = "; ".join(f"{r.category}/{r.target}: {r.detail}" for r in failed[:4])
            return self.record("lab returns to fully converged state", False, detail)
        dp = verify_mod.data_plane_checks(self.lab)
        bad = [r for r in dp if not r.passed]
        return self.record(
            "lab returns to fully converged state",
            not bad,
            "control plane and data plane healthy" if not bad else f"{len(bad)} data-plane check(s) failing",
        )

    # -- exit ---------------------------------------------------------------
    def finish(self) -> int:
        passed = sum(1 for _, ok, _ in self.results if ok)
        total = len(self.results)
        print("\n" + "-" * 78)
        for label, seconds in self.timings:
            print(f"  {label}: {seconds:.1f}s")
        print("-" * 78)
        if passed == total:
            print(f"{self.name}: PASSED ({passed}/{total} assertions)")
            return EXIT_OK
        print(f"{self.name}: FAILED ({total - passed} of {total} assertions failed)")
        for label, ok, detail in self.results:
            if not ok:
                print(f"  FAIL  {label}  {detail}")
        return EXIT_FAILED


def preflight(scn: Scenario) -> None:
    """Refuse to run against a lab that is not healthy to begin with."""
    frrjson.require_nodes(verify_mod.NODES, scn.lab)
    scn.step("Baseline: confirming the lab is converged before breaking anything")
    bad = [r for r in verify_mod.control_plane_checks(scn.lab) if not r.passed]
    if bad:
        detail = "; ".join(f"{r.category}/{r.target}" for r in bad[:5])
        raise frrjson.LabNotReady(f"lab is not healthy before the test: {detail}")
    print("   baseline is converged")


def run(main_fn) -> None:
    """Wrap a scenario main() with the shared exit-code contract."""
    try:
        sys.exit(main_fn())
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        sys.exit(EXIT_INTERRUPTED)
    except frrjson.LabNotReady as exc:
        print(f"lab is not ready: {exc}", file=sys.stderr)
        sys.exit(EXIT_CANNOT_START)
