"""Async provider operations expose the verdict a blocked CLI call hides.

Live evidence (8x RTX6000, us-central1): ``start`` settled after ~5m53s with
``finished_at`` + ``status.code: 8`` and ``details[].code: "NotEnoughResources"``
while a blocking call timed out at 300s and lost the reason.
"""

import asyncio
import json

import pytest

from coding_agent_bench import nebius_utils
from coding_agent_bench.nebius_utils import (
    NebiusCapacityError, NebiusCommandError, NebiusCommandTimeout, NebiusInstanceManager,
)

CREATE_ARGS = ["compute", "v1", "instance", "create"]
START_ARGS = ["compute", "instance", "start"]
OP_ID = "computeoperation-e00abc123"

EXHAUSTED_STATUS = {
    "code": 8,
    "details": [{
        "@type": "type.googleapis.com/nebius.common.v1.ServiceError",
        "service": "compute",
        "code": "NotEnoughResources",
        "not_enough_resources": {
            "violations": [{
                "resource_type": "virtualMachine",
                "message": "VM schedule timeout, most likely due to insufficient hardware resources",
                "requested": "8gpu-192vcpu-1744gb",
            }],
        },
        "retry_type": "NOTHING",
    }],
}


def manager(monkeypatch, responses, calls=None):
    instance = object.__new__(NebiusInstanceManager)
    instance._parent_id = "project-test"
    instance._user = "tester"
    instance._ssh_key = "ssh-rsa AAA"
    instance._service_account_id = "service-account-test"
    instance._mutation_callback = None
    instance._advisory_cache = None
    queue = list(responses)

    async def exec(args):
        if calls is not None:
            calls.append(args)
        if not queue:
            raise AssertionError(f"unexpected call: {args}")
        outcome = queue.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(instance, "exec", exec)
    monkeypatch.setattr(nebius_utils, "NEBIUS_OPERATION_POLL_SECONDS", 0.001)
    return instance


def created(operation_id=OP_ID):
    return operation_id


def pending(operation_id=OP_ID):
    return json.dumps({
        "id": operation_id, "description": "Start Instance",
        "progress_tracker": {"description": "Starting instance"},
    })


def settled(status=None, operation_id=OP_ID):
    document = {
        "id": operation_id,
        "description": "Start Instance",
        "finished_at": "2026-11-26T04:14:28.293534Z",
        "progress_tracker": {"description": "Starting instance",
                             "finished_at": "2026-11-26T04:14:28.293534Z"},
    }
    if status is not None:
        document["status"] = status
    return json.dumps(document)


def test_parse_operation_id_keeps_computeoperation_prefix():
    assert NebiusInstanceManager._parse_operation_id(OP_ID + "\n") == OP_ID
    assert NebiusInstanceManager._parse_operation_id(json.dumps({"metadata": {"id": OP_ID}})) == OP_ID
    assert NebiusInstanceManager._parse_operation_id("") is None


def test_starved_start_reports_capacity_after_provider_timeout(monkeypatch):
    calls = []
    instance = manager(monkeypatch, [
        created(), pending(), pending(), settled(EXHAUSTED_STATUS),
    ], calls)

    recorded = []
    instance._mutation_callback = lambda phase, operation: recorded.append(phase)

    with pytest.raises(NebiusCapacityError) as raised:
        asyncio.run(instance.mutate_instance("start", START_ARGS))

    assert recorded.count(nebius_utils.PoolPhase.REJECTED) == 1
    assert "--async" in calls[0]
    assert calls[1][:4] == ["compute", "instance", "operation", "get"]
    assert "notenoughresources" in str(raised.value).lower().replace("_", "")


def test_quota_status_is_not_capacity(monkeypatch):
    instance = manager(monkeypatch, [
        created(),
        settled({"code": 8, "details": [{"code": "QuotaExceeded",
                                         "message": "quota exceeded for gpu quota"}]}),
    ])

    with pytest.raises(NebiusCommandError) as raised:
        asyncio.run(instance.mutate_instance("start", START_ARGS))

    assert not isinstance(raised.value, NebiusCapacityError)


def test_successful_operation_settles_without_done_flag(monkeypatch):
    instance = manager(monkeypatch, [created(), settled()])
    assert asyncio.run(instance.mutate_instance("start", START_ARGS)) == created()


def test_pending_operation_times_out_for_reconciliation(monkeypatch):
    instance = manager(monkeypatch, [created(), pending(), pending()])
    monkeypatch.setattr(nebius_utils, "NEBIUS_OPERATION_TIMEOUT_SECONDS", 0.0)

    with pytest.raises(NebiusCommandTimeout, match="remote outcome needs reconciliation"):
        asyncio.run(instance.mutate_instance("create", CREATE_ARGS))


def test_cli_without_async_falls_back_to_blocking(monkeypatch):
    calls = []
    instance = manager(monkeypatch, [
        NebiusCommandError(CREATE_ARGS, 2, "", "Error: unknown flag: --async"),
        json.dumps({"metadata": {"id": "instance-1"}}),
    ], calls)

    asyncio.run(instance.mutate_instance("create", CREATE_ARGS))

    assert calls[0][-1] == "--async"
    assert calls[1] == CREATE_ARGS


def test_operation_settled_detection():
    assert NebiusInstanceManager._operation_settled(json.loads(pending())) is False
    assert NebiusInstanceManager._operation_settled(json.loads(settled())) is True
    assert NebiusInstanceManager._operation_settled({"done": True}) is True


def test_operation_failed_detection():
    assert NebiusInstanceManager._operation_failed(json.loads(settled())) is False
    assert NebiusInstanceManager._operation_failed(json.loads(settled(EXHAUSTED_STATUS))) is True
    assert NebiusInstanceManager._operation_failed({"status": {"code": 0}}) is False


def test_code8_without_capacity_evidence_is_not_capacity(monkeypatch):
    """RESOURCE_EXHAUSTED also covers quotas; a bare "resource" is not proof."""
    instance = manager(monkeypatch, [
        created(),
        settled({"code": 8, "details": [{"code": "Internal", "message": "resource exhausted"}]}),
    ])

    with pytest.raises(NebiusCommandError) as raised:
        asyncio.run(instance.mutate_instance("start", START_ARGS))

    assert not isinstance(raised.value, NebiusCapacityError)


def test_settled_verdict_is_not_reclassified_by_transport_wording(monkeypatch):
    """A conclusive operation verdict stays rejected even if its text says timed out."""
    recorded = []
    instance = manager(monkeypatch, [
        created(),
        settled({"code": 13, "details": [{"code": "Internal",
                                          "message": "operation timed out internally"}]}),
    ])
    instance._mutation_callback = lambda phase, operation: recorded.append(phase)

    with pytest.raises(NebiusCommandError) as raised:
        asyncio.run(instance.mutate_instance("start", START_ARGS))

    assert not isinstance(raised.value, NebiusCommandTimeout)
    assert not isinstance(raised.value, NebiusCapacityError)
    assert recorded[-1] == nebius_utils.PoolPhase.REJECTED


def test_async_success_without_operation_id_stays_uncertain(monkeypatch):
    """Never confirm an async mutation whose operation cannot be verified."""
    instance = manager(monkeypatch, ["started without an id"])

    with pytest.raises(NebiusCommandTimeout, match="no operation id"):
        asyncio.run(instance.mutate_instance("start", START_ARGS))


@pytest.mark.parametrize("read_error", [
    "rpc error: code = Unavailable desc = transport",
    "rpc error: code = PermissionDenied desc = cannot read operations",
    "rpc error: code = Internal desc = backend failure",
])
def test_failed_operation_read_does_not_mark_rejected(monkeypatch, read_error):
    """A failed read proves nothing about the mutation, so keep it pending."""
    recorded = []
    instance = manager(monkeypatch, [
        created(),
        NebiusCommandError(["compute"], 1, "", read_error),
    ])
    instance._mutation_callback = lambda phase, operation: recorded.append(phase)

    with pytest.raises(NebiusCommandTimeout, match="Unable to read Nebius start operation"):
        asyncio.run(instance.mutate_instance("start", START_ARGS))

    assert nebius_utils.PoolPhase.REJECTED not in recorded
