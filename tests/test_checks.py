"""Unit tests for verify/checks.py against captured FRR output.

Fixtures come in two flavours. The healthy ones are verbatim captures from the
converged lab. The degraded ones are those same captures with exactly one
field changed, so a failing test means the assertion logic is wrong rather than
the fixture being unrealistic.
"""

import checks


# --------------------------------------------------------------------------
# ospf_full
# --------------------------------------------------------------------------

def test_ospf_full_passes_on_reflector(load_fixture):
    """rr1 sees the other RR plus both edges."""
    passed, detail = checks.ospf_full(load_fixture("ospf_neighbor_rr1.json"), 3)
    assert passed, detail
    assert "3 Full" in detail


def test_ospf_full_passes_on_edge(load_fixture):
    """edge1 sees both reflectors and nothing else — eth3 faces another AS."""
    passed, detail = checks.ospf_full(load_fixture("ospf_neighbor_edge1.json"), 2)
    assert passed, detail


def test_ospf_full_fails_when_a_neighbor_is_stuck(load_fixture):
    passed, detail = checks.ospf_full(load_fixture("ospf_neighbor_rr1_stuck_init.json"), 3)
    assert not passed
    assert "not Full" in detail
    assert "Init" in detail


def test_ospf_full_fails_when_a_neighbor_never_appeared(load_fixture):
    """All present neighbors are Full, but one is missing entirely."""
    passed, detail = checks.ospf_full(load_fixture("ospf_neighbor_rr1_missing_one.json"), 3)
    assert not passed
    assert "expected 3" in detail


def test_ospf_full_fails_on_empty_input():
    passed, detail = checks.ospf_full({}, 3)
    assert not passed
    assert "found 0" in detail


# --------------------------------------------------------------------------
# bgp_established
# --------------------------------------------------------------------------

def test_bgp_established_passes_on_reflector(load_fixture):
    passed, detail = checks.bgp_established(
        load_fixture("bgp_summary_rr1.json"), ["10.0.0.2", "10.0.0.11", "10.0.0.12"]
    )
    assert passed, detail


def test_bgp_established_passes_on_ebgp_peer(load_fixture):
    passed, detail = checks.bgp_established(load_fixture("bgp_summary_ext1.json"), ["172.16.1.1"])
    assert passed, detail


def test_bgp_established_fails_when_peer_is_down(load_fixture):
    passed, detail = checks.bgp_established(
        load_fixture("bgp_summary_edge1_peer_down.json"), ["10.0.0.1", "10.0.0.2"]
    )
    assert not passed
    assert "10.0.0.2=Active" in detail


def test_bgp_established_fails_when_peer_is_not_configured(load_fixture):
    """A peer the config forgot is a different failure from a peer that is down."""
    passed, detail = checks.bgp_established(
        load_fixture("bgp_summary_edge1.json"), ["10.0.0.1", "10.0.0.99"]
    )
    assert not passed
    assert "not configured" in detail


# --------------------------------------------------------------------------
# prefix_present
# --------------------------------------------------------------------------

def test_prefix_present_passes(load_fixture):
    passed, detail = checks.prefix_present(
        load_fixture("bgp_prefix_edge2_reflected.json"), "100.64.1.0/24"
    )
    assert passed, detail
    assert "2 path(s)" in detail


def test_prefix_present_fails_when_absent(load_fixture):
    passed, detail = checks.prefix_present(load_fixture("bgp_prefix_absent.json"), "100.64.1.0/24")
    assert not passed
    assert "absent" in detail


def test_prefix_present_fails_on_prefix_mismatch(load_fixture):
    passed, detail = checks.prefix_present(
        load_fixture("bgp_prefix_edge2_reflected.json"), "100.64.99.0/24"
    )
    assert not passed
    assert "expected 100.64.99.0/24" in detail


# --------------------------------------------------------------------------
# reflected_via_rr — the check that proves the reflectors are doing their job
# --------------------------------------------------------------------------

def test_reflected_via_rr_passes_on_far_edge(load_fixture):
    """edge2 learned 100.64.1.0/24 through both reflectors."""
    passed, detail = checks.reflected_via_rr(load_fixture("bgp_prefix_edge2_reflected.json"))
    assert passed, detail
    assert "10.0.0.11" in detail          # originator is edge1
    assert "10.0.0.1" in detail           # cluster id is a reflector


def test_reflected_via_rr_fails_on_directly_originated_path(load_fixture):
    """ext1's own origination is a real, non-reflected path.

    This fixture is a genuine capture rather than a synthetic one, so it proves
    the check distinguishes reflected from non-reflected on real FRR output.
    """
    passed, detail = checks.reflected_via_rr(load_fixture("bgp_prefix_ext1_origin.json"))
    assert not passed
    assert "did not arrive through a reflector" in detail


def test_reflected_via_rr_fails_with_no_paths(load_fixture):
    passed, detail = checks.reflected_via_rr(load_fixture("bgp_prefix_absent.json"))
    assert not passed
    assert "no paths" in detail


# --------------------------------------------------------------------------
# route_installed
# --------------------------------------------------------------------------

def test_route_installed_passes(load_fixture):
    passed, detail = checks.route_installed(
        load_fixture("route_edge2_100_64_1.json"), "100.64.1.0/24"
    )
    assert passed, detail
    assert "installed=True" in detail


def test_route_installed_fails_when_missing(load_fixture):
    passed, detail = checks.route_installed(
        load_fixture("route_edge2_100_64_1.json"), "203.0.113.0/24"
    )
    assert not passed
    assert "not in the RIB" in detail


def test_route_installed_fails_when_not_selected(load_fixture):
    passed, detail = checks.route_installed(
        load_fixture("route_edge2_not_selected.json"), "100.64.1.0/24"
    )
    assert not passed
    assert "no entry is selected" in detail


def test_route_installed_fails_on_unresolvable_next_hop(load_fixture):
    """The signature of a missing next-hop-self: in BGP, but no usable next hop."""
    passed, detail = checks.route_installed(
        load_fixture("route_edge2_unresolvable.json"), "100.64.1.0/24"
    )
    assert not passed
    assert "no active next hop" in detail
