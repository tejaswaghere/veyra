import json
from types import SimpleNamespace

import pytest

from calibrate import brief, link, render, report, sample


def row(i=1):
    return dict(
        job=str(i),
        run_at="2026-04-01T00:00:00+00:00",
        company="Sample",
        title=f"Role {i}",
        student=False,
        description="</script><img src=x>",
        location="Pune",
        partial=False,
        group=str(i % 5),
        url="",
        lane="check",
        checks=[SimpleNamespace(code="private", evidence="<secret>")],
    )


def test_mix_and_reproducibility():
    items = [row(i) for i in range(100)]
    items.append(dict(row(2), job="another"))
    picked = sample(items)
    assert len({r["title"] for r in picked}) == 40
    assert all(sum(r["group"] == str(i) for r in picked) == 8 for i in range(5))
    assert picked == sample(list(reversed(items)))


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "https://jobs.lever.co@evil.org/",
        "https://[",
        "https://jobs.lever.co.evil.org/",
        "http://jobs.lever.co/x",
        "https://jobs.lever.co\\evil/",
    ],
)
def test_link(url):
    assert not link(url)
    assert link("https://jobs.lever.co/place/id")


def test_blind_and_escaped():
    page = render([row()])
    assert "<img" not in page and page.count("</script>") == 1
    assert '"lane"' not in page and "secret" not in page and "innerHTML" not in page
    assert "&lt;secret&gt;" in brief([row()])


def test_report(tmp_path, capsys):
    f = tmp_path / "ratings.jsonl"
    f.write_text(json.dumps(dict(job="1", run_at=row()["run_at"], intent="maybe", note="secret")))
    report([row(), row(2)], f)
    output = capsys.readouterr().out
    assert "maybe 1 skip 0 unknown 1" in output and "secret" not in output
    with pytest.raises(ValueError, match="Unknown review"):
        report([row(2)], f)
