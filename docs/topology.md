# Topology

Six nodes in three roles across three autonomous systems.

```
                           AS 65000  (the network under test)
     ┌───────────────────────────────────────────────────────────────┐
     │                                                               │
     │      rr1  ═══════════ 10.1.0.0/30 ═══════════  rr2            │
     │   10.0.0.1                                   10.0.0.2         │
     │      │ ╲                                       ╱ │            │
     │      │  ╲ 10.1.2.0/30              10.1.3.0/30 ╱  │           │
     │      │   ╲                                   ╱   │            │
     │      │    ╲                                 ╱    │            │
     │      │     ╲                               ╱     │            │
     │      │      ╲                             ╱      │            │
     │      │       ╲                           ╱       │            │
     │ 10.1.1.0/30   ╲                         ╱   10.1.4.0/30       │
     │      │         ╲                       ╱        │             │
     │      ▼          ╲─────────────────────╱         ▼             │
     │    edge1                                      edge2           │
     │  10.0.0.11                                  10.0.0.12         │
     │      │                                          │             │
     └──────┼──────────────────────────────────────────┼─────────────┘
            │ 172.16.1.0/30                            │ 172.16.2.0/30
          (eBGP)                                     (eBGP)
            │                                          │
          ext1                                       ext2
        AS 65001                                   AS 65002
   advertises 100.64.1.0/24                 advertises 100.64.2.0/24
        └────────── both also advertise 100.64.99.0/24 ─────────┘
```

Each edge connects to **both** reflectors: edge1 via 10.1.1.0/30 to rr1 and 10.1.3.0/30 to
rr2; edge2 via 10.1.2.0/30 to rr1 and 10.1.4.0/30 to rr2.

## Roles

**rr1, rr2, the route reflectors.** Both are in AS 65000. They peer with each other as plain
iBGP (neither is a client of the other) and reflect between the clients. Having two means
each client learns every prefix twice, once per cluster, so losing one reflector does not
black-hole anything.

**edge1, edge2, the RR clients.** Each connects to both reflectors and holds one eBGP session
to an external AS. Each applies `next-hop-self` toward both reflectors, without which
eBGP-learned routes would be reflected carrying a next hop that the IGP cannot resolve.

**ext1, ext2, the external ASes.** Separate autonomous systems standing in for a customer and
a peer. Each originates its own test prefix, and both originate the contested
`100.64.99.0/24`.

## Protocol layering

1. **OSPF area 0** carries only the loopbacks and the internal point-to-point links. It
   exists to make every loopback reachable from every internal node, which is what the iBGP
   sessions ride on.
2. **iBGP over loopbacks** carries the actual customer prefixes. Because the sessions are
   sourced from loopbacks rather than physical interfaces, a link failure is invisible to
   them as long as OSPF still has any path.
3. **eBGP on the edges** learns prefixes from the external ASes and injects them into the
   overlay.

That layering is what Scenario 1 demonstrates: cutting a physical link causes an OSPF
reroute in about a tenth of a second and the BGP sessions on top never notice.

## Expected steady state

- OSPF: 3 Full neighbors on each reflector, 2 on each edge.
- iBGP: 5 sessions Established (rr1↔rr2, and each edge to each reflector).
- eBGP: 2 sessions Established, seen from both ends.
- edge2 holds `100.64.1.0/24` with two paths, one per reflector cluster; edge1 likewise for
  `100.64.2.0/24`.
- Both prefixes are selected and installed on the edges and on both reflectors, since the
  reflectors sit in the forwarding path.
- `ext1 → ext2` forwards end to end, transiting edge1, a reflector, and edge2.

`verify/verify.py` asserts all of this, 36 checks in total. Full addressing is in
[addressing.md](addressing.md).
