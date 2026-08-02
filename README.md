# Routing Lab as Code

[![lab-ci](https://github.com/hanksqt/Routing-Lab-as-Code/actions/workflows/lab-ci.yml/badge.svg)](https://github.com/hanksqt/Routing-Lab-as-Code/actions/workflows/lab-ci.yml)

A six-node routing lab that stands up an OSPF underlay, an iBGP overlay with redundant
route reflectors, and eBGP peering to two external autonomous systems — then **proves with
code** that routes propagate and that the network reconverges when things break.

The lab deploys, verifies itself, survives three injected faults, and tears down on a free
GitHub Actions runner in a couple of minutes. A green check on this repo means the topology
came up, every adjacency formed, every prefix propagated through a route reflector, traffic
forwarded end to end across three ASes, and the network healed from a link loss, a
reflector loss, and an eBGP failover.

## Topology

```mermaid
graph TB
    subgraph AS65000["AS 65000 — the network under test"]
        rr1["<b>rr1</b> — route reflector<br/>10.0.0.1"]
        rr2["<b>rr2</b> — route reflector<br/>10.0.0.2"]
        edge1["<b>edge1</b> — RR client<br/>10.0.0.11"]
        edge2["<b>edge2</b> — RR client<br/>10.0.0.12"]
        rr1 ---|"10.1.0.0/30"| rr2
        rr1 ---|"10.1.1.0/30"| edge1
        rr1 ---|"10.1.2.0/30"| edge2
        rr2 ---|"10.1.3.0/30"| edge1
        rr2 ---|"10.1.4.0/30"| edge2
    end
    ext1["<b>ext1</b> — AS 65001<br/>advertises 100.64.1.0/24"]
    ext2["<b>ext2</b> — AS 65002<br/>advertises 100.64.2.0/24"]
    edge1 ---|"172.16.1.0/30 — eBGP"| ext1
    edge2 ---|"172.16.2.0/30 — eBGP"| ext2
```

Internal links are OSPF area 0 and also carry iBGP over loopbacks. Both external ASes
additionally advertise a shared prefix, `100.64.99.0/24`, which exists so there is
something for BGP best-path selection to actually choose between.

The redundancy is deliberate: every edge has two internal paths and two reflectors, so no
single link or single reflector failure should black-hole a prefix. Proving that is the
point of the lab. Full addressing is in [docs/addressing.md](docs/addressing.md).

## Why FRRouting instead of cEOS

This is a deliberate trade-off, and it is the reason the lab can validate itself:

- **It runs in CI.** FRR containers are ~150 MB and need no license, so a GitHub Actions
  runner can stand up the whole lab, verify it, and tear it down. cEOS cannot: the image is
  licensed, gated behind an Arista account, and roughly 2 GB per node. The self-verifying
  pipeline is the headline feature here, and only FRR makes it possible.
- **Anyone can clone and run it.** No registration wall.
- **The routing concepts are identical.** OSPF areas, iBGP, route reflectors,
  next-hop-self, eBGP, best-path selection — FRR does all of it with Cisco-flavoured
  syntax. Nothing about the skill on display changes.

This pairs with my [Config Compliance Auditor](https://github.com/hanksqt), which audits
Arista configs against a golden baseline. That project checks **static compliance**; this
one checks **dynamic behaviour** — that the running control plane actually converges and
reflects routes.

## Quick start

Requires Linux (or WSL2) with Docker and [containerlab](https://containerlab.dev/).

```bash
git clone https://github.com/hanksqt/Routing-Lab-as-Code.git && cd Routing-Lab-as-Code
```

Deploy, verify, run every failover scenario, then tear down:

```bash
make all
```

Or step by step:

```bash
make deploy && make verify
```

| Target | What it does |
|---|---|
| `make deploy` | `containerlab deploy` the six-node topology |
| `make verify` | Poll until converged, print a 36-check table, write `reports/converged.md` |
| `make scenarios` | Run all three failover scenarios |
| `make test` | Unit tests only — no lab, no Docker |
| `make destroy` | Tear the lab down |

`make` is a convenience, not a dependency — CI calls the scripts directly, and so can you:

```bash
sudo containerlab deploy -t routing-lab.clab.yml
python3 verify/verify.py --wait 120 --report reports/converged.md
python3 scenarios/fail_link.py && python3 scenarios/fail_node.py && python3 scenarios/ebgp_failover.py
sudo containerlab destroy -t routing-lab.clab.yml --cleanup
```

The only Python dependency is `pytest`, and only for the unit tests — `verify.py` and the
scenarios are pure standard library.

## What "verified" means

`verify/verify.py` encodes the lab's full expected end state as 36 checks and **polls**
until they pass, so convergence becomes a measured number rather than a hope:

```
CONVERGED: 36/36 checks passed, 0 failed, in 18.7s
```

It asserts, in order: OSPF neighbor counts are 3 on each reflector and 2 on each edge and
all Full; every loopback is reachable from every internal node; all five iBGP sessions and
all four eBGP sessions are Established; each far edge holds the opposite AS's prefix **with
an originator-id and cluster-list**, proving it arrived through a reflector rather than a
back-door full mesh; both prefixes are installed and selected in the RIB on the edges and
both reflectors; and traffic forwards end to end between the two external ASes.

Exit codes are deliberately split so CI can tell failure modes apart:

| Code | Meaning |
|---|---|
| `0` | Converged, every prefix where it should be |
| `1` | Ran fine, but a check failed — an adjacency down, a missing prefix |
| `2` | Could not start — lab not deployed, container missing |
| `130` | Interrupted |

## Failover scenarios

Each script captures a baseline, refuses to run against an unhealthy lab, injects exactly
one fault, times the reconvergence, restores what it broke in a `finally` block, and proves
the lab healed. Measured on a laptop:

| Scenario | What it proves | Reconvergence |
|---|---|---|
| [`fail_link.py`](scenarios/fail_link.py) | Downing `edge1:eth1` reroutes OSPF via rr2 while the iBGP sessions **never reset** | **0.1s** |
| [`fail_node.py`](scenarios/fail_node.py) | Isolating rr1 leaves the prefix reflected by rr2 alone, forwarding intact | **8.0s** |
| [`ebgp_failover.py`](scenarios/ebgp_failover.py) | The whole AS moves off the preferred ext1 path to ext2, then reverts | **0.5s** / 2.5s revert |

Scenario 1 is the headline: physical link loss with *zero* control-plane disruption. The
assertion is not "the sessions came back" but that their uptime only ever increased — a
session that dropped and re-formed would restart near zero.

## Design decisions

**Why `next-hop-self` is not optional.** Without it, edge2 receives `100.64.1.0/24` with a
next hop of `172.16.1.2`, which lives inside AS 65001 and is not in the IGP. The prefix
would appear in `show ip bgp` and never install in the RIB. If you ever see a prefix in BGP
but not in the route table, this is almost always why — and `checks.route_installed` is
written specifically to catch it.

**Why two route reflectors.** A single reflector is a single point of failure for the
entire overlay. With two, each edge learns every prefix twice, once per cluster — visible
in the verification output as two paths with different cluster-lists. Scenario 2 removes
one and shows the prefix survives.

**Why assert on JSON, not screen-scraped text.** FRR emits structured output for every
`show` command the lab needs. Field names stay stable across releases; column layouts do
not. It also means `checks.py` is pure functions over parsed JSON, so the entire checking
surface is unit-tested against captured fixtures with no lab running.

**Why the exit codes are split.** "The lab never came up" and "the lab came up wrong" need
different responses in CI. Collapsing both into `1` throws that away.

**Why BGP timers are 3/9.** An isolated router still has a live TCP stack, so it blackholes
silently rather than sending a reset, and peers only give up when the hold timer expires.
At the 180s default, Scenario 2 shows nothing for three minutes. This also strengthens
Scenario 1: the session survives a link loss even with a nine-second hold time, because
rerouting takes a tenth of a second.

**Why the test prefixes are real addresses, not blackholes.** A blackhole route *discards*
packets, so any data-plane test against one fails by construction. `100.64.1.0/24` is a
real address on ext1's loopback; the connected route is still an exact match for the
`network` statement, so origination is unchanged, but the prefix is reachable. The shared
`100.64.99.0/24` *is* a blackhole, because it exists only to be selected and never
forwarded to.

**Why the data-plane test runs ext1 → ext2.** Testing edge-to-prefix would fail for a
second, subtler reason: the edges never advertise internal space to the external ASes, so a
ping sourced from an edge loopback has no return path. Going external-to-external transits
the entire lab — edge1, a reflector, edge2 — and is routable in both directions.

## Notes on the environment

**The FRR image lives on quay.io.** Docker Hub's `frrouting/frr` was abandoned at `v8.4.0`
in December 2022. Current images are at `quay.io/frrouting/frr`, where tags carry no `v`
prefix. This lab pins `10.4.4`.

**`docker stop` cannot be used to simulate node failure.** containerlab wires nodes with
veth pairs created at deploy time and moved into each container's network namespace.
Stopping a container destroys that namespace, which destroys its end of every veth *and
takes the peer end with it* — rr1 comes back with only `lo` and `eth0`, and rr2 has lost
the link it shared with rr1. There is no per-node rewire, so Scenario 2 isolates all
data-plane links instead: identical from the rest of the network's point of view, and
exactly reversible.

**The lab uses its own management subnet** (`172.20.21.0/24`) rather than containerlab's
`172.20.20.0/24` default, so it can coexist with other labs on the same host.

## Repo layout

```
routing-lab.clab.yml       containerlab topology — link order defines interface names
configs/<node>/            frr.conf, daemons, vtysh.conf per node
verify/
  frrjson.py               vtysh JSON wrapper; separates "not deployed" from "command failed"
  checks.py                pure assertions over parsed JSON — no Docker, no network
  report.py                console / Markdown / JSON rendering
  verify.py                entry point: polling, reporting, exit codes
scenarios/                 three self-restoring fault injections
tests/                     unit tests + captured JSON fixtures
.github/workflows/         unit job (every push) and lab job (deploy + verify + scenarios)
```

`configs/<node>/vtysh.conf` exists because the FRR image ships none, and without it every
`vtysh` call writes warnings to stderr. Shipping it keeps stderr empty, which means any
stderr output is a genuine error worth surfacing.
