#!/usr/bin/env python3
"""Scenario 3 — eBGP path preference and failover.

Both external ASes advertise 100.64.99.0/24. edge1 tags everything it learns
from AS 65001 with local-preference 200, so the whole of AS 65000 should prefer
the ext1 path even on edge2, which has its own directly-connected eBGP path to
the same prefix via ext2.

That second part is the interesting bit: edge2 deliberately ignores its own
external peer because a policy applied on the far side of the AS outranks it.
LOCAL_PREF is carried across iBGP, which is exactly why it can do that.

Then the edge1<->ext1 link goes down and the entire AS should fall back to the
ext2 path. The measured number is how long that takes.
"""

import sys
import time

import _scenario as S

LAB = S.DEFAULT_LAB
SHARED = "100.64.99.0/24"
EDGE1_LOOPBACK, EDGE2_LOOPBACK = "10.0.0.11", "10.0.0.12"
INTERNAL = ["rr1", "rr2", "edge2"]
PREFERRED_LOCPRF = 200


def locprf(node, prefix, lab):
    p = S.best_path(node, prefix, lab)
    return None if p is None else p.get("locPrf")


def main() -> int:
    scn = S.Scenario(
        "Scenario 3 — eBGP preference and failover",
        f"{SHARED} is advertised by both ASes; local-preference {PREFERRED_LOCPRF} "
        f"via edge1 should win AS-wide, then survive losing that path",
        LAB,
    )
    scn.banner()
    S.preflight(scn)

    scn.step(f"Confirming {SHARED} is advertised by both external ASes")
    for node in ("ext1", "ext2"):
        scn.record(f"{node} originates {SHARED}", S.has_prefix(node, SHARED, LAB))

    scn.step(f"Confirming AS 65000 prefers the edge1 path (local-preference {PREFERRED_LOCPRF})")
    for node in INTERNAL:
        nh = S.best_nexthop(node, SHARED, LAB)
        lp = locprf(node, SHARED, LAB)
        scn.record(
            f"{node} best path for {SHARED} points at edge1",
            nh == EDGE1_LOOPBACK,
            f"next hop {nh}, locPrf {lp}",
        )

    # edge2 preferring a remote path over its own eBGP peer is the whole point.
    edge2_nh = S.best_nexthop("edge2", SHARED, LAB)
    scn.record(
        "edge2 prefers the remote edge1 path over its own directly-connected eBGP peer",
        edge2_nh == EDGE1_LOOPBACK,
        f"next hop {edge2_nh} (its own eBGP peer would be 172.16.2.2)",
    )

    restored = False
    try:
        scn.step("Injecting fault: down edge1:eth3, the link to ext1")
        t0 = time.time()
        S.link_set("edge1", "eth3", "down", LAB)

        # Failed over means every internal router now points at edge2 instead.
        def failed_over():
            return all(S.best_nexthop(n, SHARED, LAB) == EDGE2_LOOPBACK for n in ("rr1", "rr2"))

        ok, elapsed = scn.poll_until(failed_over, timeout=120, interval=0.25, since=t0)
        scn.timing("eBGP failover to AS 65002", elapsed)

        for node in ("rr1", "rr2"):
            nh = S.best_nexthop(node, SHARED, LAB)
            scn.record(
                f"{node} failed over to the edge2 path",
                nh == EDGE2_LOOPBACK,
                f"next hop now {nh}, locPrf {locprf(node, SHARED, LAB)}",
            )

        # edge2 should now use its own local eBGP path rather than any next hop
        # inside the core, so its best path is the directly-learned one.
        e2 = S.best_path("edge2", SHARED, LAB)
        e2_peer = ((e2 or {}).get("peer") or {}).get("peerId")
        scn.record(
            "edge2 now uses its own eBGP path to ext2",
            e2 is not None and e2_peer == "172.16.2.2",
            f"best path learned from {e2_peer}",
        )

        scn.record(f"{SHARED} never disappeared from the AS", S.has_prefix("rr1", SHARED, LAB))

    finally:
        scn.step("Restoring: up edge1:eth3")
        try:
            S.link_set("edge1", "eth3", "up", LAB)
            restored = True
            print("   link restored")
        except Exception as exc:  # pragma: no cover
            print(f"   RESTORE FAILED: {exc}", file=sys.stderr)

    if restored:
        scn.step("Waiting for the preferred path to be reinstated")
        back, elapsed = scn.poll_until(
            lambda: all(S.best_nexthop(n, SHARED, LAB) == EDGE1_LOOPBACK for n in INTERNAL),
            timeout=150, interval=1,
        )
        scn.timing("reversion to the preferred path", elapsed)
        scn.record(
            "AS 65000 reverts to preferring ext1 once the link returns",
            back,
            f"rr1 next hop {S.best_nexthop('rr1', SHARED, LAB)}",
        )
        scn.verify_healed()

    return scn.finish()


if __name__ == "__main__":
    S.run(main)
