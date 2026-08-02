# Routing Lab as Code

A reproducible six-node routing lab that stands up an OSPF underlay, an iBGP overlay with
redundant route reflectors, and eBGP peering to two external autonomous systems — then
proves with code that routes propagate and that the network reconverges when things break.

Built on [FRRouting](https://frrouting.org/) and [containerlab](https://containerlab.dev/),
so the whole thing deploys, verifies itself, and tears down on a free GitHub Actions runner.

> **Status: under construction.** Being built phase by phase. This README is a placeholder;
> the full write-up (topology diagram, design decisions, run instructions) lands in Phase 8.

## Build progress

- [x] Phase 0 — Environment and scaffold
- [ ] Phase 1 — Topology stands up
- [ ] Phase 2 — OSPF underlay
- [ ] Phase 3 — iBGP and route reflectors
- [ ] Phase 4 — eBGP and external ASes
- [ ] Phase 5 — Verification tooling
- [ ] Phase 6 — Failover scenarios
- [ ] Phase 7 — CI pipeline
- [ ] Phase 8 — README and docs

## Pinned versions

| Component | Version | Notes |
|-----------|---------|-------|
| FRRouting | `quay.io/frrouting/frr:10.4.4` | quay.io, not Docker Hub — see below |
| containerlab | 0.77.0 | |

**On the image registry:** the `frrouting/frr` repository on Docker Hub was abandoned at
`v8.4.0` in December 2022. FRR publishes current images to `quay.io/frrouting/frr`, where
tags carry no `v` prefix. Anything pinning a Docker Hub tag above `v8.4.0` will not resolve.

## Requirements

- Linux (or WSL2) with Docker and containerlab
- Python 3.9+ for the verification tooling
