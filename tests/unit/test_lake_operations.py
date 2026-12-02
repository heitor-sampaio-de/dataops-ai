from collections.abc import Callable

import pytest

from dataops_ai.lake.iam import BUCKETS, READS, WRITES, Identity, policy_for
from dataops_ai.lake.operations import guarded_publication, guarded_query
from dataops_ai.lake.preflight import StorageUnavailable


@pytest.mark.parametrize("operation", ["query", "publication"])
def test_interrupted_operation_blocks_until_recovery(operation: str) -> None:
    mounted = True
    commits: list[str] = []

    def check() -> None:
        if not mounted:
            raise StorageUnavailable("volume_unavailable", "external")

    def interrupted_stage() -> str:
        nonlocal mounted
        mounted = False
        return "staged"

    def publish(value: str) -> str:
        commits.append(value)
        return value

    def run(work: Callable[[], str]) -> str:
        if operation == "query":
            return guarded_query(check, work)
        return guarded_publication(check, work, publish)

    with pytest.raises(StorageUnavailable, match="volume_unavailable"):
        run(interrupted_stage)
    assert commits == []
    with pytest.raises(StorageUnavailable, match="volume_unavailable"):
        run(lambda: pytest.fail("Work performed while storage was unavailable"))
    mounted = True
    assert run(lambda: "verified") == "verified"
    assert commits == (["verified"] if operation == "publication" else [])


@pytest.mark.parametrize("identity", list(READS))
def test_policy_boundaries(identity: Identity) -> None:
    grants = {
        (action, resource)
        for statement in policy_for(identity)["Statement"]
        for action in statement["Action"]
        for resource in statement["Resource"]
    }
    assert ("s3:*", "*") not in grants
    assert all("*" not in action for action, _ in grants)
    assert all(resource != "*" for _, resource in grants)
    for bucket in BUCKETS:
        arn = f"arn:aws:s3:::{bucket}"
        assert (("s3:GetObject", f"{arn}/*") in grants) == (bucket in READS[identity])
        assert (("s3:PutObject", f"{arn}/*") in grants) == (bucket in WRITES[identity])
        assert (("s3:CreateBucket", arn) in grants) == (identity == "storage_admin")
        assert ("s3:DeleteObject", f"{arn}/*") not in grants
