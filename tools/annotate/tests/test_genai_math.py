"""Math in chat turns: shown legibly with no TeX engine, and always escaped."""

from annotate.main import chat_markdown, chat_view


def render(text: str) -> str:
    return chat_markdown.render(text)


def test_display_math_block_and_inline():
    html = render("$$\n\\sum_{i=1}^{n} i \\le n^2\n$$\n\nThen **this**.")
    assert '<div class="math math--display"' in html
    assert "∑<sub>i=1</sub><sup>n</sup> i ≤ n<sup>2</sup></div>" in html
    assert "<strong>this</strong>" in html and "$$" not in html
    html = render("\\[\nx \\neq y\n\\]")
    assert '<div class="math math--display"' in html and ">x ≠ y</div>" in html
    # $$...$$ inside a paragraph stays in the paragraph.
    html = render("so $$a \\times b$$ here")
    assert '<p>so <span class="math math--display" title="a \\times b">a × b</span> here</p>' in html


def test_inline_math():
    html = render("let $x_1 \\ge \\alpha$ and \\(a \\cdot b \\rightarrow \\infty\\) hold")
    assert '<span class="math math--inline" title="x_1 \\ge \\alpha">x<sub>1</sub> ≥ α</span>' in html
    assert '<span class="math math--inline" title="a \\cdot b \\rightarrow \\infty">a · b → ∞</span>' in html


def test_prices_are_not_math():
    for text in ("It costs $5 and $10.", "between $5 and $ 10", "a $5/$10 fee", "pay $3$4", "from $5 to $8.50, or $12"):
        assert "math" not in render(text), text
    assert "<p>It costs $5 and $10.</p>" in render("It costs $5 and $10.")


def test_math_in_code_is_untouched():
    html = render("use `$x^2$` and `\\(y\\)`\n\n```\n$$\\alpha$$\n```\n\n    $$\\beta$$\n")
    assert "math" not in html
    assert "<code>$x^2$</code>" in html and "<code>\\(y\\)</code>" in html
    assert "$$\\alpha$$" in html and "$$\\beta$$" in html


def test_html_in_math_is_escaped():
    for text in ('$<script>alert("x")</script>$', '$$<img src=x onerror=alert(1)>$$',
                 '\\(\\text{<b>"q"</b>}\\)', '$\\frac{<i>}{"}$', '$\\unknown{<u>}$'):
        html = render(text)
        assert "<script" not in html and "<img" not in html and "<b>" not in html and "<i>" not in html and "<u>" not in html, html
        # Quotes mean "not math" (shell commands escape brackets too), so only
        # the samples without them become math; all of them stay escaped.
        if '"' not in text:
            assert 'class="math' in html
        assert html.count('"') % 2 == 0  # no attribute broken by a quote


def test_markdown_still_works_around_math():
    html = render("- item $a^2$\n- **bold** and [link](https://example.com)\n\n| a | b |\n|---|---|\n| $x$ | 2 |")
    assert "<li>item <span" in html and "<strong>bold</strong>" in html and 'href="https://example.com"' in html
    assert "<td><span class=\"math math--inline\"" in html


def test_chat_view_renders_math():
    chats = chat_view('[{"turns": [{"role": "assistant", "text": "So $\\\\pi r^2$."}]}]')
    assert '<span class="math math--inline" title="\\pi r^2">π r<sup>2</sup></span>' in chats[0]["turns"][0]["html"]


def test_shell_escaped_brackets_are_not_math():
    from annotate.main import chat_markdown
    html = chat_markdown.render(r"bash -lc find /usr -type f \( -iname '*junit*jar' -o -iname 'hamcrest*jar' \) | head")
    assert "math" not in html and "junit" in html
    assert 'class="math' in chat_markdown.render(r"the area is \(\pi r^2\) here")
