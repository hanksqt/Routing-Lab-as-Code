#!/usr/bin/env python3
"""Scenario 1 — OSPF reconverges around a lost link, iBGP never notices.

Takes down edge1:eth1, its link to rr1. Because the edge1<->rr1 iBGP session is
built on loopbacks rather than that interface, OSPF should reroute to 10.0.0.1
through rr2 and the BGP session should stay up the entire time.

This is the headline result of the design: physical link loss with zero
control-plane disruption, because every edge has two internal paths.

The strong assertion is not "the sessions are up afterwards" but that their
uptime only ever increased. A session that dropped and re-formed would restart
its uptime near zero, so monotonic uptime proves it never reset at all.
"""

import sys
import time

import _scenario as S

LAB = S.DEFAULT_LAB
VICTIM_NODE, VICTIM_IFACE = "edge1", "eth1"
RR1_LOOPBACK = "10.0.0.1"
VIA_RR2 = "10.1.3.1"      # edge1's next hop toward rr2
FAR_PREFIX = "100.64.2.0/24"
HOLD_WINDOW = 10          # seconds to keep watching after the reroute


def route_nexthops(node, prefix, lab):
    rt = S.frrjson.show(node, f"show ip route {prefix}", lab)
    hops = []
    for entry in rt.get(prefix, []):
        if entry.get("selected"):
            hops += [h.get("ip") for h in entry.get("nexthops", []) if h.get("ip")]
    return hops


def main() -> int:
    scn = S.Scenario(
        "Scenario 1 — link failure, OSPF reroutes and iBGP survives",
        f"down {VICTIM_NODE}:{VICTIM_IFACE} (its link to rr1)",
        LAB,
    )
    scn.banner()
    S.preflight(scn)

    scn.step("Recording pre-fault state")
    uptimes_before = S.session_uptimes(VICTIM_NODE, LAB)
    established_before = S.established_count(VICTIM_NODE, LAB)
    hops_before = route_nexthops(VICTIM_NODE, f"{RR1_LOOPBACK}/32", LAB)
    print(f"   BGP sessions Established on {VICTIM_NODE}: {established_before}")
    print(f"   path to {RR1_LOOPBACK}: via {', '.join(hops_before) or 'unknown'}")
    print(f"   session uptimes (ms): {uptimes_before}")

    restored = False
    try:
        scn.step(f"Injecting fault: ip link set {VICTIM_IFACE} down on {VICTIM_NODE}")
        t0 = time.time()
        S.link_set(VICTIM_NODE, VICTIM_IFACE, "down", LAB)

        # Reconverged means the surviving path to rr1's loopback is via rr2.
        def rerouted():
            return route_nexthops(VICTIM_NODE, f"{RR1_LOOPBACK}/32", LAB) == [VIA_RR2]

        ok, elapsed = scn.poll_until(rerouted, timeout=90, interval=0.1, since=t0)
        scn.timing("OSPF reconvergence", elapsed)
        scn.record(
            f"OSPF reroutes {RR1_LOOPBACK} via rr2",
            ok,
            f"next hop now {route_nexthops(VICTIM_NODE, f'{RR1_LOOPBACK}/32', LAB)}",
        )

        # The reroute is near-instant because both paths were already installed,
        # so hold the fault in place and keep watching to give the "nothing
        # flapped" claim a real observation window behind it.
        scn.step(f"Holding the link down for {HOLD_WINDOW}s while watching the overlay")

        def observe():
            return (
                S.established_count(VICTIM_NODE, LAB),
                S.has_prefix(VICTIM_NODE, FAR_PREFIX, LAB),
            )

        samples = scn.sample_for(HOLD_WINDOW, observe, interval=0.25)
        good = [s for s in samples if isinstance(s, tuple)]
        min_sessions = min((s[0] for s in good), default=-1)
        prefix_held = all(s[1] for s in good)

        scn.record(
            "BGP session count never dropped while the link was down",
            min_sessions == established_before and len(good) > 10,
            f"{len(good)} samples over {HOLD_WINDOW}s, minimum observed {min_sessions}, baseline {established_before}",
        )
        scn.record(
            f"{FAR_PREFIX} stayed in edge1's table throughout",
            prefix_held,
            f"present in {sum(1 for s in good if s[1])}/{len(good)} samples",
        )

        scn.step("Confirming the iBGP sessions never actually reset")
        uptimes_after = S.session_uptimes(VICTIM_NODE, LAB)
        survived, reset = [], []
        for peer, before in uptimes_before.items():
            after = uptimes_after.get(peer)
            (survived if after is not None and after >= before else reset).append(peer)
        scn.record(
            "iBGP sessions did not flap (uptime only increased)",
            not reset and len(survived) == len(uptimes_before) and survived,
            f"{len(survived)}/{len(uptimes_before)} sessions kept climbing"
            + (f"; reset: {reset}" if reset else ""),
        )

    finally:
        scn.step(f"Restoring: ip link set {VICTIM_IFACE} up on {VICTIM_NODE}")
        try:
            S.link_set(VICTIM_NODE, VICTIM_IFACE, "up", LAB)
            restored = True
            print("   link restored")
        except Exception as exc:  # pragma: no cover - restoration is best effort
            print(f"   RESTORE FAILED: {exc}", file=sys.stderr)

    if restored:
        scn.verify_healed()

    return scn.finish()


if __name__ == "__main__":
    S.run(main)
