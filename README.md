# Routing Lab as Code

[![lab-ci](https://github.com/hanksqt/Routing-Lab-as-Code/actions/workflows/lab-ci.yml/badge.svg)](https://github.com/hanksqt/Routing-Lab-as-Code/actions/workflows/lab-ci.yml)

Six FRR routers in containerlab: an OSPF underlay, an iBGP overlay with two route
reflectors, and eBGP out to a pair of external autonomous systems.

The part I care about is that it checks itself. On every push, GitHub Actions stands up the
whole topology, runs 36 assertions against the control and data plane, breaks the network
three different ways, and tears it down. About three minutes on a free runner.

So a green badge up there means the topology came up, every adjacency formed, prefixes
propagated through a route reflector, traffic crossed all three ASes, and the network healed
from a link failure, a reflector failure, and an eBGP failover.

## Topology

```mermaid
graph TB
    subgraph AS65000["AS 65000"]
        rr1["<b>rr1</b> route reflector<br/>10.0.0.1"]
        rr2["<b>rr2</b> route reflector<br/>10.0.0.2"]
        edge1["<b>edge1</b> RR client<br/>10.0.0.11"]
        edge2["<b>edge2</b> RR client<br/>10.0.0.12"]
        rr1 ---|"10.1.0.0/30"| rr2
        rr1 ---|"10.1.1.0/30"| edge1
        rr1 ---|"10.1.2.0/30"| edge2
        rr2 ---|"10.1.3.0/30"| edge1
        rr2 ---|"10.1.4.0/30"| edge2
    end
    ext1["<b>ext1</b> AS 65001<br/>100.64.1.0/24"]
    ext2["<b>ext2</b> AS 65002<br/>100.64.2.0/24"]
    edge1 ---|"172.16.1.0/30 eBGP"| ext1
    edge2 ---|"172.16.2.0/30 eBGP"| ext2
```

Internal links run OSPF area 0 and also carry iBGP over loopbacks. Both external ASes
advertise a third prefix, `100.64.99.0/24`, so BGP has something to actually choose between.

Every edge has two internal paths and two reflectors, so nothing single should be able to
black-hole a prefix. The scenario scripts exist to prove that rather than assume it. Full
addressing is in [docs/addressing.md](docs/addressing.md).

## Why FRR and not cEOS

I use Arista cEOS in my Config Compliance Auditor, so this was a real decision, not a
default.

FRR images are about 290 MB and need no license, which means a free GitHub runner can deploy
the lab, verify it, and destroy it. cEOS can't do that. It's licensed, gated behind an
Arista account, and roughly 2 GB per node. The self-verifying pipeline is the whole reason
this repo exists, and only FRR makes it possible. Nobody has to sign up for anything to
clone this and run it.

None of the routing concepts change. OSPF areas, route reflectors, next-hop-self, best-path
selection, FRR does all of it with Cisco-flavored syntax.

The two projects pair up, which is deliberate. The auditor checks configs against a golden
baseline, so it's static compliance. This one checks that the running control plane actually
converges and reflects routes, so it's dynamic behavior.

## Running it

You need Linux (or WSL2) with Docker and [containerlab](https://containerlab.dev/).

```bash
git clone https://github.com/hanksqt/Routing-Lab-as-Code.git && cd Routing-Lab-as-Code
```

Deploy, verify, run all three failover scenarios, then tear it down:

```bash
make all
```

| Target | What it does |
|---|---|
| `make deploy` | Stand up the six-node topology |
| `make verify` | Poll until converged, print the check table, write `reports/converged.md` |
| `make scenarios` | Run all three failover scenarios |
| `make test` | Unit tests only, no lab and no Docker |
| `make destroy` | Tear it down |

`make` is a convenience. CI calls the scripts directly and you can too:

```bash
sudo containerlab deploy -t routing-lab.clab.yml
```

```bash
python3 verify/verify.py --wait 120 --report reports/converged.md
```

```bash
python3 scenarios/fail_link.py && python3 scenarios/fail_node.py && python3 scenarios/ebgp_failover.py
```

The only Python dependency is pytest, and that's just for the unit tests. `verify.py` and the
scenarios are pure standard library.

## What "verified" actually means

`verify/verify.py` encodes the expected end state as 36 checks and polls until they pass, so
convergence comes out as a number instead of a feeling:

```
CONVERGED: 36/36 checks passed, 0 failed, in 18.7s
```

It walks OSPF neighbor counts (3 on each reflector, 2 on each edge, all Full), loopback
reachability from every internal node, all five iBGP sessions, all four eBGP sessions, and
then the interesting one: whether each far edge holds the opposite AS's prefix carrying an
originator-id and a cluster-list. That last check is what proves the route came through a
reflector instead of the edges having quietly formed a full mesh behind my back. After that
it confirms both prefixes are installed and selected in the RIB on the edges and on both
reflectors, and that traffic forwards end to end from ext1 to ext2.

Exit codes are split so CI can tell the failure modes apart:

| Code | Meaning |
|---|---|
| `0` | Converged, every prefix where it should be |
| `1` | Ran fine, but a check failed. An adjacency down, a missing prefix |
| `2` | Couldn't start. Lab not deployed, container missing |
| `130` | Interrupted |

## Failover scenarios

Each script grabs a baseline, refuses to run if the lab is already unhealthy, injects one
fault, times the reconvergence, restores what it broke in a `finally` block, and then
confirms the lab healed. Numbers below are from my laptop:

| Scenario | What it proves | Reconvergence |
|---|---|---|
| [`fail_link.py`](scenarios/fail_link.py) | Downing `edge1:eth1` reroutes OSPF via rr2 while the iBGP sessions never reset | 0.1s |
| [`fail_node.py`](scenarios/fail_node.py) | Isolating rr1 leaves the prefix reflected by rr2 alone, forwarding intact | 8.0s |
| [`ebgp_failover.py`](scenarios/ebgp_failover.py) | The whole AS moves off the preferred ext1 path to ext2, then reverts | 0.5s, 2.5s back |

Scenario 1 is the one I'd point at in an interview. Cutting edge1's link to rr1 reroutes OSPF
in about a tenth of a second and the iBGP sessions never notice, because they ride loopbacks
instead of that interface. The assertion is that session uptime only ever climbed. A session
that dropped and reformed would restart near zero, so that's a much stronger claim than
checking the sessions are up again at the end.

## Design decisions

**next-hop-self isn't optional here.** Without it, edge2 receives `100.64.1.0/24` with a next
hop of `172.16.1.2`, which lives inside AS 65001 and isn't in the IGP. The prefix shows up in
`show ip bgp` and then never installs. If you ever see a prefix in BGP but not in the route
table, that's usually why, and `checks.route_installed` exists to catch exactly that.

**Two reflectors, because one is a single point of failure** for the entire overlay. With
two, each edge learns every prefix twice, once per cluster, which you can see in the
verification output as two paths with different cluster-lists.

**JSON instead of parsing text.** FRR emits structured output for every show command this lab
needs, and field names survive version bumps a lot better than column layouts do. It also
keeps `checks.py` as pure functions over parsed JSON, so the entire checking surface is unit
tested against captured fixtures with no lab running at all.

**BGP timers at 3/9 rather than the 180s default.** An isolated router still has a live TCP
stack, so it blackholes quietly instead of sending a reset, and its peers just wait out the
hold timer. At the default, scenario 2 sits there showing nothing for three minutes. Tuning
it also makes scenario 1 a stronger result, since the session survives a link loss even with
a nine second hold time.

**Real addresses for the test prefixes, not blackholes.** A blackhole route discards packets,
so any data-plane test aimed at one fails by construction. `100.64.1.0/24` is a real address
on ext1's loopback, and the connected route still exactly matches the `network` statement, so
origination is unchanged. The shared `100.64.99.0/24` is a blackhole, since it only ever
exists to be selected and never forwarded to.

**The ping runs ext1 to ext2, not edge to prefix.** Edge to prefix would fail for a second and
subtler reason: the edges never advertise internal space to the external ASes, so a ping
sourced from an edge loopback has no return path. External to external transits the entire
lab and routes cleanly both directions.

## Things that bit me

**The FRR image moved.** Docker Hub's `frrouting/frr` was abandoned at `v8.4.0` in December
2022. Current images live on `quay.io/frrouting/frr`, where tags carry no `v` prefix. This
lab pins `10.4.4`.

**`docker stop` can't simulate node failure.** containerlab creates veth pairs at deploy time
and moves them into each container's network namespace. Stopping a container destroys that
namespace, which kills its end of every veth and takes the peer end with it. rr1 came back
with only `lo` and `eth0`, and rr2 had lost the link they shared. There's no per-node rewire,
so scenario 2 downs all of rr1's data-plane links instead. Identical from everyone else's
point of view, and reversible.

**Management subnet.** The lab pins `172.20.21.0/24` instead of containerlab's
`172.20.20.0/24` default, so it can sit alongside other labs on the same host.

## Layout

```
routing-lab.clab.yml       containerlab topology, link order defines interface names
configs/<node>/            frr.conf, daemons, vtysh.conf per node
verify/
  frrjson.py               vtysh JSON wrapper, separates "not deployed" from "command failed"
  checks.py                pure assertions over parsed JSON, no Docker, no network
  report.py                console, Markdown and JSON rendering
  verify.py                entry point: polling, reporting, exit codes
scenarios/                 three self-restoring fault injections
tests/                     unit tests and captured JSON fixtures
.github/workflows/         unit job on every push, lab job that deploys and verifies
```

`configs/<node>/vtysh.conf` is in there because the FRR image doesn't ship one, and without
it every `vtysh` call writes warnings to stderr. With it, stderr stays empty, so anything
that does turn up on stderr is a real error worth looking at.
