from __future__ import annotations

from veyra.normalize.text import clean_text, find_any, first_matching, fold, sentences, strip_html


def test_strip_html_blocks_and_lists() -> None:
    html = "<p>About us</p><ul><li>Python</li><li>SQL &amp; ML</li></ul><p>Apply&nbsp;now<br>today</p>"
    assert strip_html(html) == "About us\n• Python\n• SQL & ML\nApply now\ntoday"


def test_strip_html_greenhouse_escaped_content() -> None:
    """Greenhouse `content` is HTML-escaped HTML."""
    escaped = "&lt;p&gt;We need &lt;strong&gt;0–2 years&lt;/strong&gt; of experience.&lt;/p&gt;"
    assert strip_html(escaped) == "We need 0-2 years of experience."


def test_strip_html_none() -> None:
    assert strip_html(None) is None


def test_clean_text_and_fold() -> None:
    assert clean_text("Engineer III – Backend\n\n\n\nPune") == "Engineer III - Backend\n\nPune"
    assert fold("  AI/ML  Intern —\n6 months ") == "ai/ml intern - 6 months"


def test_sentences() -> None:
    text = "Minimum 2.5 years required. Python is a plus!\n• Docker\n- Git; Linux"
    assert sentences(text) == ["Minimum 2.5 years required.", "Python is a plus!", "Docker", "Git;", "Linux"]


def test_whole_word_matching() -> None:
    assert find_any(["intern"], "internal tools", whole_word=True) is None
    assert find_any(["intern"], "Summer intern role", whole_word=True) is not None
    assert first_matching(["graduate analyst", "analyst"], "graduate analyst") == "graduate analyst"
    assert find_any([], "anything") is None
