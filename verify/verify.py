#!/usr/bin/env python3
"""Verify that the routing lab converged and that every prefix is where it should be.

Encodes the lab's full expected end state:

  1. OSPF: rr1 and rr2 each have 3 Full neighbors, edge1 and edge2 each have 2.
  2. Every loopback is reachable from every internal node.
  3. iBGP: rr1<->rr2 Established, both edges Established to both RRs.
  4. eBGP: edge1<->ext1 and edge2<->ext2 Established.
  5. edge2 holds 100.64.1.0/24, and its path carries a cluster-list (reflected).
  6. edge1 holds 100.64.2.0/24, likewise.
  7. Data plane: traffic forwards end to end between the two external ASes.

Exit codes, kept identical to the Config Compliance Auditor on purpose:

  0   everything converged and every prefix is where it should be
  1   the run finished but a check failed (an adjacency down, a missing prefix)
  2   the run could not start (lab not deployed, a container missing)
  130 interrupted
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import checks  # noqa: E402
import frrjson  # noqa: E402
from report import Result, render_console, summarise, write_report  # noqa: E402

EXIT_OK, EXIT_CHECK_FAILED, EXIT_CANNOT_START, EXIT_INTERRUPTED = 0, 1, 2, 130

NODES = ["rr1", "rr2", "edge1", "edge2", "ext1", "ext2"]

# Each RR sees the other RR plus both edges; each edge sees both RRs.
OSPF_EXPECT = {"rr1": 3, "rr2": 3, "edge1": 2, "edge2": 2}

LOOPBACKS = {"rr1": "10.0.0.1", "rr2": "10.0.0.2", "edge1": "10.0.0.11", "edge2": "10.0.0.12"}

IBGP_EXPECT = {
    "rr1": ["10.0.0.2", "10.0.0.11", "10.0.0.12"],
    "rr2": ["10.0.0.1", "10.0.0.11", "10.0.0.12"],
    "edge1": ["10.0.0.1", "10.0.0.2"],
    "edge2": ["10.0.0.1", "10.0.0.2"],
}

EBGP_EXPECT = {
    "edge1": ["172.16.1.2"],
    "edge2": ["172.16.2.2"],
    "ext1": ["172.16.1.1"],
    "ext2": ["172.16.2.1"],
}

# The far edge must hold the opposite AS's prefix, and it must have arrived
# through a reflector rather than directly.
REFLECTED = [("edge2", "100.64.1.0/24"), ("edge1", "100.64.2.0/24")]

# Both reflectors sit in the forwarding path, so they must install it too.
RIB_EXPECT = [
    ("edge2", "100.64.1.0/24"), ("edge1", "100.64.2.0/24"),
    ("rr1", "100.64.1.0/24"), ("rr1", "100.64.2.0/24"),
    ("rr2", "100.64.1.0/24"), ("rr2", "100.64.2.0/24"),
]

# Sourced from a real address inside each advertised prefix, so the return path
# is a routed prefix rather than link-local transit addressing.
DATAPLANE = [
    ("ext1", "100.64.1.1", "100.64.2.1"),
    ("ext2", "100.64.2.1", "100.64.1.1"),
]


def control_plane_checks(lab: str) -> list[Result]:
    """Everything that can be read from FRR's control plane. Cheap; safe to poll."""
    results: list[Result] = []

    for node, expected in OSPF_EXPECT.items():
        passed, detail = checks.ospf_full(
            frrjson.show(node, "show ip ospf neighbor", lab), expected
        )
        results.append(Result("OSPF", node, f"{expected} neighbors Full", passed, detail))

    for node, peers in IBGP_EXPECT.items():
        passed, detail = checks.bgp_established(
            frrjson.show(node, "show ip bgp summary", lab), peers
        )
        results.append(Result("iBGP", node, "sessions Established", passed, detail))

    for node, peers in EBGP_EXPECT.items():
        passed, detail = checks.bgp_established(
            frrjson.show(node, "show ip bgp summary", lab), peers
        )
        results.append(Result("eBGP", node, "sessions Established", passed, detail))

    for node, prefix in REFLECTED:
        blob = frrjson.show(node, f"show ip bgp {prefix}", lab)
        passed, detail = checks.prefix_present(blob, prefix)
        results.append(Result("Prefix", node, f"holds {prefix}", passed, detail))
        passed, detail = checks.reflected_via_rr(blob)
        results.append(Result("Reflection", node, f"{prefix} via RR", passed, detail))

    for node, prefix in RIB_EXPECT:
        passed, detail = checks.route_installed(
            frrjson.show(node, f"show ip route {prefix}", lab), prefix
        )
        results.append(Result("RIB", node, f"{prefix} installed", passed, detail))

    return results


def data_plane_checks(lab: str) -> list[Result]:
    """Actual forwarding. Slower, so this runs after the control plane settles."""
    results: list[Result] = []

    for src, src_ip in LOOPBACKS.items():
        for dst, dst_ip in LOOPBACKS.items():
            if src == dst:
                continue
            ok, detail = frrjson.ping(src, dst_ip, source=src_ip, count=2, lab=lab)
            results.append(Result("Underlay", f"{src} -> {dst}", "loopback reachable", ok, detail))

    for src, src_ip, dst_ip in DATAPLANE:
        ok, detail = frrjson.ping(src, dst_ip, source=src_ip, count=3, lab=lab)
        results.append(Result("Data plane", f"{src} {src_ip} -> {dst_ip}", "end to end", ok, detail))

    return results


def run_once(lab: str) -> list[Result]:
    return control_plane_checks(lab) + data_plane_checks(lab)


def poll(lab: str, wait: int, quiet: bool) -> tuple[list[Result], float, bool]:
    """Poll the control plane until it settles, then verify forwarding.

    Polling rather than sleeping once is the point of this tool: it turns "the
    lab eventually works" into a measured time to convergence.
    """
    start = time.time()
    attempt = 0

    while True:
        attempt += 1
        cp = control_plane_checks(lab)
        elapsed = time.time() - start
        if all(r.passed for r in cp):
            break
        if elapsed >= wait:
            break
        if not quiet:
            failed = sum(1 for r in cp if not r.passed)
            print(f"  [{elapsed:5.1f}s] attempt {attempt}: {failed} check(s) still failing, retrying...",
                  file=sys.stderr)
        time.sleep(2)

    # Forwarding can lag the control plane slightly; retry inside the budget.
    dp = data_plane_checks(lab)
    while not all(r.passed for r in dp) and (time.time() - start) < wait:
        time.sleep(2)
        dp = data_plane_checks(lab)

    results = cp + dp
    return results, time.time() - start, all(r.passed for r in results)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify the routing lab converged and every prefix propagated.",
    )
    parser.add_argument("--wait", type=int, default=0, metavar="N",
                        help="poll until all checks pass or N seconds elapse (default: check once)")
    parser.add_argument("--report", metavar="PATH",
                        help="write a report; format chosen by extension (.md or .json)")
    parser.add_argument("--lab", default=frrjson.DEFAULT_LAB,
                        help="containerlab lab name (default: %(default)s)")
    parser.add_argument("--quiet", action="store_true", help="suppress polling progress")
    args = parser.parse_args()

    try:
        frrjson.require_nodes(NODES, args.lab)

        if args.wait > 0:
            if not args.quiet:
                print(f"Polling for convergence (up to {args.wait}s)...", file=sys.stderr)
            results, elapsed, converged = poll(args.lab, args.wait, args.quiet)
        else:
            start = time.time()
            results = run_once(args.lab)
            elapsed = time.time() - start
            converged = all(r.passed for r in results)

    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
    except frrjson.LabNotReady as exc:
        print(f"lab is not ready: {exc}", file=sys.stderr)
        return EXIT_CANNOT_START
    except frrjson.FrrCommandError as exc:
        print(f"FRR command failed: {exc}", file=sys.stderr)
        return EXIT_CANNOT_START

    print(render_console(results, elapsed, converged))

    if args.report:
        path = write_report(args.report, results, elapsed, converged)
        print(f"\nreport written to {path}")

    passed, failed, total = summarise(results)
    if converged:
        print(f"\nConverged in {elapsed:.1f}s. All {total} checks passed.")
        return EXIT_OK
    print(f"\n{failed} of {total} checks failed after {elapsed:.1f}s.", file=sys.stderr)
    return EXIT_CHECK_FAILED


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(EXIT_INTERRUPTED)
