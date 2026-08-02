"""Assertions over parsed FRR JSON.

Every function here is pure: it takes already-parsed JSON and returns
(passed, detail). Nothing in this module talks to Docker or the network, which
is what lets tests/test_checks.py exercise the whole checking surface against
captured fixtures with no lab running — the same trick the Config Compliance
Auditor uses when it injects a fake device.

Field names below match FRR 10.4 output, captured from the live lab into
tests/fixtures/ rather than assumed.
"""

from __future__ import annotations

CheckResult = tuple[bool, str]


def _neighbor_entries(neighbor_json: dict):
    """Yield (router_id, entry) for every OSPF neighbor entry.

    FRR keys neighbors by router-id, with a list value because a pair of
    routers can be adjacent over more than one link.
    """
    for router_id, entries in (neighbor_json.get("neighbors") or {}).items():
        if isinstance(entries, dict):
            entries = [entries]
        for entry in entries:
            yield router_id, entry


def ospf_full(neighbor_json: dict, expected_count: int) -> CheckResult:
    """Every OSPF neighbor is Full, and there are exactly expected_count of them.

    FRR reports nbrState like "Full/-" or "Full/DR"; the part before the slash
    is the adjacency state and the part after is the DR role, which is "-" on
    point-to-point links.
    """
    total, full, stuck = 0, [], []
    for router_id, entry in _neighbor_entries(neighbor_json):
        total += 1
        state = entry.get("nbrState") or entry.get("converged") or ""
        iface = entry.get("ifaceName", "?")
        if state.split("/")[0] == "Full":
            full.append(f"{router_id}({iface})")
        else:
            stuck.append(f"{router_id}({iface})={state or 'unknown'}")

    if stuck:
        return False, f"{len(stuck)} of {total} neighbors not Full: " + ", ".join(sorted(stuck))
    if len(full) != expected_count:
        return False, f"expected {expected_count} Full neighbors, found {len(full)}: " + ", ".join(sorted(full))
    return True, f"{len(full)} Full: " + ", ".join(sorted(full))


def bgp_established(summary_json: dict, expected_peers) -> CheckResult:
    """Every expected peer is Established with a sane prefix count.

    `show ip bgp summary json` nests the address family, so the peers live at
    ipv4Unicast.peers. The fallback to the top level keeps this working if a
    caller passes the inner object directly.
    """
    af = summary_json.get("ipv4Unicast") or summary_json
    peers = af.get("peers") or {}

    problems, good = [], []
    for peer in expected_peers:
        info = peers.get(peer)
        if info is None:
            problems.append(f"{peer}=not configured")
            continue
        state = info.get("state") or info.get("peerState") or "unknown"
        if state != "Established":
            problems.append(f"{peer}={state}")
            continue
        pfx = info.get("pfxRcd", 0)
        if not isinstance(pfx, int) or pfx < 0:
            problems.append(f"{peer}=Established but pfxRcd={pfx!r}")
            continue
        good.append(f"{peer}({pfx})")

    if problems:
        return False, "; ".join(problems)
    return True, f"{len(good)} Established (peer(prefixes)): " + ", ".join(good)


def _paths(bgp_prefix_json: dict):
    return bgp_prefix_json.get("paths") or []


def prefix_present(bgp_prefix_json: dict, prefix: str) -> CheckResult:
    """The prefix exists in the BGP table with at least one valid, best path."""
    got = bgp_prefix_json.get("prefix")
    paths = _paths(bgp_prefix_json)

    if not paths:
        return False, f"{prefix} absent from the BGP table"
    if got and got != prefix:
        return False, f"expected {prefix}, table returned {got}"

    valid = [p for p in paths if p.get("valid")]
    if not valid:
        return False, f"{prefix} present with {len(paths)} path(s) but none valid"

    best = [p for p in valid if (p.get("bestpath") or {}).get("overall")]
    if not best:
        return False, f"{prefix} has {len(valid)} valid path(s) but none selected as best"

    reason = (best[0].get("bestpath") or {}).get("selectionReason", "?")
    return True, f"{prefix}: {len(paths)} path(s), {len(valid)} valid, best chosen on '{reason}'"


def reflected_via_rr(bgp_prefix_json: dict) -> CheckResult:
    """The prefix arrived through a route reflector, not directly.

    A reflected path carries ORIGINATOR_ID (the client that first advertised
    it) and a non-empty CLUSTER_LIST (the reflectors it passed through). A path
    learned directly from a peer has neither, so this is the check that proves
    the reflectors are actually doing their job rather than the edges having
    quietly formed a full mesh.
    """
    paths = _paths(bgp_prefix_json)
    if not paths:
        return False, "no paths to inspect"

    reflected = []
    for p in paths:
        originator = p.get("originatorId")
        cluster = p.get("clusterList") or {}
        cluster_list = cluster.get("list") if isinstance(cluster, dict) else cluster
        if originator and cluster_list:
            reflected.append(f"origin={originator} via cluster {','.join(cluster_list)}")

    if not reflected:
        return False, (
            f"none of {len(paths)} path(s) carry both originatorId and clusterList "
            "— the prefix did not arrive through a reflector"
        )
    return True, f"{len(reflected)} of {len(paths)} path(s) reflected: " + "; ".join(reflected)


def route_installed(route_json: dict, prefix: str) -> CheckResult:
    """The prefix is in the RIB, selected, with a resolvable next hop.

    This is the check that catches a missing next-hop-self: the prefix shows up
    in `show ip bgp` but never installs here, because its next hop sits in
    another AS and the IGP cannot resolve it.
    """
    entries = route_json.get(prefix) or []
    if not entries:
        return False, f"{prefix} not in the RIB"

    selected = [e for e in entries if e.get("selected")]
    if not selected:
        protos = ", ".join(sorted({e.get("protocol", "?") for e in entries}))
        return False, f"{prefix} in the RIB ({protos}) but no entry is selected"

    entry = selected[0]
    nexthops = entry.get("nexthops") or []
    active = [h for h in nexthops if h.get("active") or h.get("fib")]
    if not active:
        return False, f"{prefix} selected but has no active next hop (unresolvable)"

    hops = ", ".join(h.get("ip") or h.get("interfaceName", "?") for h in active)
    installed = entry.get("installed", False)
    return True, f"{prefix} via {entry.get('protocol', '?')} installed={installed} nexthops: {hops}"
