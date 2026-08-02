#!/usr/bin/env python3
"""Scenario 2 — route reflector redundancy.

Isolates rr1 completely by downing all three of its data-plane links, so from
every other router's point of view the reflector has vanished. edge2 should keep
100.64.1.0/24, now reflected only by rr2, and traffic should keep flowing end to
end between the external ASes.

This proves the second reflector is not decoration. In the healthy lab edge2
holds two copies of the prefix, one per reflector cluster; while rr1 is isolated
it should hold one, and it should be rr2's.

On why this isolates rather than runs `docker stop`
---------------------------------------------------
containerlab wires nodes with veth pairs created at deploy time and moved into
each container's network namespace. Stopping a container destroys that
namespace, which destroys its end of every veth and takes the peer end with it:
after `docker start`, rr1 comes back with only lo and its management interface,
and rr2 has lost the link it shared with rr1. There is no per-node rewire, so
`docker stop` is a one-way operation that a self-restoring scenario cannot use.

Downing every data-plane link produces the same thing the rest of the network
can observe -- adjacencies drop, sessions drop, reflected paths are withdrawn --
and is exactly reversible. What it does not simulate is loss of rr1's own state,
since FRR keeps running inside the isolated container.

That difference is why the lab tunes BGP timers to 3/9. An isolated router still
has a live TCP stack, so it silently blackholes rather than sending a reset, and
its peers only give up when the hold timer expires. At the 180s default this
scenario would take three minutes to show anything; at 3/9 it takes under ten
seconds. Killing the process instead would be detected instantly, but only
because the kernel sends a reset on the peer's behalf -- which is precisely the
failure mode a real router crash does not always give you.
"""

import sys
import time

import _scenario as S

LAB = S.DEFAULT_LAB
VICTIM = "rr1"
VICTIM_LINKS = ["eth1", "eth2", "eth3"]
RR1_CLUSTER, RR2_CLUSTER = "10.0.0.1", "10.0.0.2"
PREFIX = "100.64.1.0/24"
SURVIVORS = ["rr2", "edge1", "edge2", "ext1", "ext2"]


def main() -> int:
    scn = S.Scenario(
        "Scenario 2 — route reflector failure, the overlay survives",
        f"isolate {VICTIM} entirely and prove {PREFIX} is still reflected by rr2",
        LAB,
    )
    scn.banner()
    S.preflight(scn)

    scn.step("Recording pre-fault state")
    clusters_before = S.cluster_ids("edge2", PREFIX, LAB)
    print(f"   edge2 holds {PREFIX} reflected by clusters: {clusters_before}")
    scn.record(
        "baseline: prefix arrives through both reflectors",
        sorted(clusters_before) == sorted([RR1_CLUSTER, RR2_CLUSTER]),
        f"clusters {clusters_before}",
    )

    restored = False
    try:
        scn.step(f"Injecting fault: downing {', '.join(VICTIM_LINKS)} on {VICTIM}")
        t0 = time.time()
        for iface in VICTIM_LINKS:
            S.link_set(VICTIM, iface, "down", LAB)

        # Reconverged means edge2 now sees the prefix only via rr2's cluster.
        def only_rr2():
            return S.cluster_ids("edge2", PREFIX, LAB) == [RR2_CLUSTER]

        ok, elapsed = scn.poll_until(only_rr2, timeout=120, interval=0.25, since=t0)
        scn.timing("iBGP reconvergence onto rr2", elapsed)

        clusters_after = S.cluster_ids("edge2", PREFIX, LAB)
        scn.record(
            f"edge2 still holds {PREFIX} after rr1 is gone",
            S.has_prefix("edge2", PREFIX, LAB),
            f"clusters now {clusters_after}",
        )
        scn.record(
            "the surviving path is reflected by rr2",
            clusters_after == [RR2_CLUSTER],
            f"expected ['{RR2_CLUSTER}'], got {clusters_after}",
        )

        scn.step("Confirming the prefix is still installed and forwarding still works")
        installed = S.frrjson.show("edge2", f"show ip route {PREFIX}", LAB).get(PREFIX, [])
        selected = [e for e in installed if e.get("selected")]
        scn.record(f"{PREFIX} still selected in edge2's RIB", bool(selected),
                   f"{len(selected)} selected entry/entries")

        ping_ok, detail = S.frrjson.ping("ext2", "100.64.1.1", source="100.64.2.1", count=3, lab=LAB)
        scn.record("data plane still forwards across the surviving reflector", ping_ok, detail)

        scn.step("Confirming every surviving node is still healthy")
        for node in SURVIVORS:
            try:
                n = S.established_count(node, LAB)
                scn.record(f"{node} still has BGP sessions up", n > 0, f"{n} Established")
            except Exception as exc:
                scn.record(f"{node} still has BGP sessions up", False, str(exc))

    finally:
        scn.step(f"Restoring: bringing {', '.join(VICTIM_LINKS)} back up on {VICTIM}")
        try:
            for iface in VICTIM_LINKS:
                S.link_set(VICTIM, iface, "up", LAB)
            restored = True
            print("   links restored")
        except Exception as exc:  # pragma: no cover
            print(f"   RESTORE FAILED: {exc}", file=sys.stderr)

    if restored:
        scn.step("Waiting for rr1 to rejoin the overlay")
        rejoined, elapsed = scn.poll_until(
            lambda: sorted(S.cluster_ids("edge2", PREFIX, LAB)) == sorted([RR1_CLUSTER, RR2_CLUSTER]),
            timeout=150, interval=1,
        )
        scn.timing("rr1 rejoin", elapsed)
        scn.record("rr1 rejoins and reflects again",
                   rejoined, f"clusters {S.cluster_ids('edge2', PREFIX, LAB)}")
        scn.verify_healed(timeout=150)

    return scn.finish()


if __name__ == "__main__":
    S.run(main)
