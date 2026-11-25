"""`aximprint ingest --scope` (`ingest/scope.py`): a shared sensor's foreign traffic is dropped
before windowing, and the drop is counted."""
import pytest

from aximprint.events import FlowEvent, IdentityEvent, SensorHealthEvent
from aximprint.ingest.scope import ScopeFilter, parse_scope


def test_scope_keeps_flows_with_either_end_inside_and_counts_the_rest():
    f = ScopeFilter(parse_scope(["10.76.0.0/16", "10.200.254.0/24"]))
    evs = [FlowEvent(ts=1, src_ip="10.76.0.2", dst_ip="1.1.1.1"),      # outbound: kept
           FlowEvent(ts=2, src_ip="10.1.100.3", dst_ip="1.182.75.1"),  # a replica: dropped
           FlowEvent(ts=3, src_ip="10.1.100.3", dst_ip="10.200.254.10"),
           IdentityEvent(ts=4, kind="dns", ip="10.159.1.2"),
           IdentityEvent(ts=5, kind="dns", ip=""),
           SensorHealthEvent(ts=6, kind="capture_loss")]
    kept = list(f(evs))
    assert [e.ts for e in kept] == [1, 3, 5, 6]
    assert f.dropped == {"FlowEvent": 1, "IdentityEvent": 1}


def test_a_bad_cidr_is_refused_by_name():
    with pytest.raises(ValueError, match="10.76.0.0/33"):
        parse_scope(["10.76.0.0/33"])
