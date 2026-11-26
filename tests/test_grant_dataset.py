from grant_dataset import merge_access

OWNER = {"role": "OWNER", "userByEmail": "a@x.com"}
W = {"role": "WRITER", "userByEmail": "sa-call@p.iam.gserviceaccount.com"}
R = {"role": "READER", "userByEmail": "sa-staff-ops@p.iam.gserviceaccount.com"}


def test_keeps_existing_in_order_and_adds_missing():
    existing = [{"role": "READER", "specialGroup": "projectReaders"}, OWNER, W]
    out = merge_access(existing, [W, R])
    assert out == existing + [R]


def test_second_merge_changes_nothing():
    once = merge_access([OWNER], [W, R])
    assert merge_access(once, [W, R]) == once
