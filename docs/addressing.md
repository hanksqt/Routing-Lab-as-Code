# Addressing plan

Every address here is a contract between `routing-lab.clab.yml` and the per-node
`configs/<node>/frr.conf`. The clab `links:` order is what assigns `ethN` names, so if the
two drift apart, OSPF silently fails to form an adjacency and the symptom looks like a
routing bug rather than a wiring one. Phase 1 of the build existed solely to catch that
before routing could mask it.

## Loopbacks

Used for the OSPF router-id and as the iBGP peering source, so sessions survive the loss of
any single link.

| Node  | Loopback   | Role                      |
|-------|------------|---------------------------|
| rr1   | 10.0.0.1   | Route reflector           |
| rr2   | 10.0.0.2   | Route reflector           |
| edge1 | 10.0.0.11  | RR client, eBGP to 65001  |
| edge2 | 10.0.0.12  | RR client, eBGP to 65002  |
| ext1  | 10.0.0.101 | External AS 65001         |
| ext2  | 10.0.0.102 | External AS 65002         |

ext1 and ext2 additionally carry a real address inside the prefix they advertise
(`100.64.1.1/24` and `100.64.2.1/24`), so the advertised range is reachable. See the README
for why this is a real address rather than a blackhole static.

## Internal links (OSPF area 0, point-to-point)

| Link          | Subnet      | A-side          | B-side            |
|---------------|-------------|-----------------|-------------------|
| rr1 ↔ rr2     | 10.1.0.0/30 | rr1 eth1 = .1   | rr2 eth1 = .2     |
| rr1 ↔ edge1   | 10.1.1.0/30 | rr1 eth2 = .1   | edge1 eth1 = .2   |
| rr1 ↔ edge2   | 10.1.2.0/30 | rr1 eth3 = .1   | edge2 eth1 = .2   |
| rr2 ↔ edge1   | 10.1.3.0/30 | rr2 eth2 = .1   | edge1 eth2 = .2   |
| rr2 ↔ edge2   | 10.1.4.0/30 | rr2 eth3 = .1   | edge2 eth2 = .2   |

All internal interfaces are `ip ospf network point-to-point`, which skips DR/BDR election
on what are already two-router segments.

## External links (eBGP)

| Link           | Subnet        | Edge side         | Ext side        |
|----------------|---------------|-------------------|-----------------|
| edge1 ↔ ext1   | 172.16.1.0/30 | edge1 eth3 = .1   | ext1 eth1 = .2  |
| edge2 ↔ ext2   | 172.16.2.0/30 | edge2 eth3 = .1   | ext2 eth1 = .2  |

`eth3` on both edges is deliberately **not** in OSPF, since it faces another autonomous
system.

## Advertised prefixes

| Origin       | Prefix          | Purpose |
|--------------|-----------------|---------|
| ext1         | 100.64.1.0/24   | Should reach edge2 via a reflector |
| ext2         | 100.64.2.0/24   | Should reach edge1 via a reflector |
| ext1 *and* ext2 | 100.64.99.0/24 | Contested prefix for best-path selection (Scenario 3) |

`100.64.0.0/10` is RFC 6598 shared address space, chosen so nothing in the lab can collide
with a real LAN or the public internet.

## Management

containerlab attaches every node to a management bridge on `eth0`. This lab pins that to
`172.20.21.0/24` with a dedicated bridge name, instead of containerlab's `172.20.20.0/24`
default, so it can be deployed alongside other labs on the same host.

Runtime container names follow containerlab's convention: `clab-routing-lab-<node>`.

## BGP sessions

| Type | Session | Notes |
|---|---|---|
| iBGP | rr1 ↔ rr2 | Plain iBGP, each is **not** a client of the other |
| iBGP | rr1 ↔ edge1, edge2 | Reflector to client |
| iBGP | rr2 ↔ edge1, edge2 | Reflector to client |
| eBGP | edge1 ↔ ext1 | AS 65000 ↔ 65001 |
| eBGP | edge2 ↔ ext2 | AS 65000 ↔ 65002 |

All sessions run `timers 3 9` rather than the 180s default hold time; see the README for
why. iBGP sessions use `update-source lo`, and both edges apply `next-hop-self` toward both
reflectors.
