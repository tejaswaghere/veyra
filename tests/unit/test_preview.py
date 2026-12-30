import csv
from dataclasses import replace

import pytest

from veyra.digest.preview import Card, Part, attachment, pack, units
from veyra.evaluate.explain import FIXTURE_NOW as NOW
from veyra.store.receipts import (
    RejectedDelivery,
    UncertainDelivery,
    delivered,
    dispatch,
    new_match,
    receipts,
    reconcile,
)


def example(n=0):
    return Card(
        f"vy_{n}",
        "Co",
        "<script>🧑‍💻" * 30,
        "check",
        "Pune",
        "Internship",
        "Python & ML",
        ("Availability",),
        "https://jobs.lever.co/a",
        "lever",
        "Today",
        f"vy_{n}",
    )


def plan(cards):
    return pack(cards, now=NOW, total=len(cards), boards=1, limit=650)


def test_empty_heartbeat():
    (part,) = plan([])
    assert b"No new" in part.body and not part.visible


def test_whole_card_splitting():
    cards = [example(i) for i in range(10)]
    parts = plan(cards)
    assert len(parts) > 1
    assert [job for p in parts for job, _, _ in p.visible] == [c.job for c in cards]
    for p in parts:
        body = p.body.decode()
        assert units(body) <= 650 and "<script>" not in body
        assert body.count("<b>") == body.count("</b>")
        assert all(job in body for job, _, _ in p.visible)


def test_csv_safety():
    part = attachment(
        [
            replace(example(), title="   =DANGEROUS()", company="\t+123"),
            replace(example(2), lane="exclude"),
        ]
    )
    _, fields = csv.reader(part.body.decode("utf-8-sig").splitlines())
    assert fields[2:4] == ["'+123", "'=DANGEROUS()"] and not part.visible


def test_resume_failed_attachment(tmp_path):
    path = tmp_path / "receipts.db"
    parts = [*plan([example()]), attachment([example()])]

    def fail_csv(p):
        if p.kind == "csv":
            raise RejectedDelivery("secret")
        return 42

    with receipts(path) as db:
        with pytest.raises(RejectedDelivery, match="Transport rejected"):
            dispatch(db, "a", parts, fail_csv)
        assert delivered(db) == {"vy_0": "check"}
    with receipts(path) as db:
        sent = []
        dispatch(db, "a", parts, lambda p: sent.append(p.kind) or 43)
        dispatch(db, "a", parts, lambda _: pytest.fail("already sent"))
        assert sent == ["csv"]
        assert not new_match(example(), delivered(db))
        assert not new_match(replace(example(1), group="vy_0"), delivered(db))
        promoted = replace(example(), lane="apply")
        assert new_match(promoted, delivered(db))
        dispatch(db, "b", plan([promoted]), lambda _: 44)
        assert not new_match(promoted, delivered(db))
        with pytest.raises(ValueError, match="Plan changed"):
            dispatch(db, "a", plan([]), lambda _: 45)


@pytest.mark.parametrize("remote", [None, 55])
def test_unknown_delivery_blocks_retry(tmp_path, remote):
    with receipts(tmp_path / "receipts.db") as db:
        parts = [Part("message", b"1", (("a", "a", "check"),)), Part("message", b"2", (("b", "b", "apply"),))]

        def transport(p):
            if p.body == b"2":
                raise TimeoutError("secret")
            return 1

        with pytest.raises(UncertainDelivery, match="Check delivery"):
            dispatch(db, "d", parts, transport)
        assert delivered(db) == {"a": "check"}
        with pytest.raises(UncertainDelivery, match="Pending"):
            dispatch(db, "d", parts, lambda _: pytest.fail("ambiguous timeout"))
        reconcile(db, "d", 1, remote)
        sent = []
        dispatch(db, "d", parts, lambda p: sent.append(p.body) or 56)
        assert sent == ([] if remote else [b"2"])
        assert delivered(db) == {"a": "check", "b": "apply"}


def test_csv_alone_cannot_claim_notification(tmp_path):
    with receipts(tmp_path / "data") as db:
        dispatch(db, "a", [attachment([example()])], lambda _: 22)
        assert not delivered(db)
        with pytest.raises(ValueError):
            dispatch(db, "b", [Part("csv", b"csv", (("1", "1", "apply"),))], lambda _: 23)
