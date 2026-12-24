"""Cleaning and sorting of knowledge files (ADR 0047). The rule under test: nothing is lost without being said, and no
figure, sentence or table row is ever taken out as a repeat."""

import json
import zipfile
from datetime import date

import pytest

from app.adapters.parsers import HtmlParser, JsonParser, PptxParser, TextParser
from app.domain import Block
from app.services import kbclean as k
from app.services.chunking import chunk_blocks
from app.services.documents import DocumentError, detect_type

pytestmark = [pytest.mark.unit, pytest.mark.brain]
MENU = ["Try now", "Get support", "Customer support", "Ask Auro"]


def blocks(text):
    return TextParser().parse_text(text).blocks


def texts(cleaned):
    return [b.text for b in cleaned.blocks]


def site(n=20, extra=()):
    f = k.Furniture()
    for i in range(n):
        f.add(f"https://x.in/a/page-{i}", blocks("\n".join([f"Own line {i}", *MENU, *extra])))
    return f.lines()


# ── what may go, and what never does ──

def test_a_menu_on_many_pages_stays_in_one_place_only():
    lines = site()
    home = next(iter(lines.values()))[0]
    page = blocks("\n".join(["The locker rent depends on its size", *MENU]))
    assert texts(k.clean(page, lines, "https://x.in/a/other")) == ["The locker rent depends on its size"]
    assert texts(k.clean(page, lines, home))[1:] == MENU  # nothing leaves the knowledge base


def test_a_repeated_label_between_real_lines_is_kept():
    lines = site(extra=["Eligibility"])
    got = texts(k.clean(blocks("Eligibility\nBe 18 years or older\nBe a citizen of India"), lines, "https://x.in/new"))
    assert got == ["Eligibility", "Be 18 years or older", "Be a citizen of India"]


@pytest.mark.parametrize("line", [
    "Call 1800 1200 1200", "Annual fee: ₹499", "Rate: 7.25% p.a.", "Fee | Rs. 100",
    "Staff accounts of the Bank are not eligible for this offer unless the Bank has said so in writing."])
def test_figures_rows_and_sentences_are_never_furniture(line):
    lines = site(extra=[line])
    assert line in texts(k.clean(blocks("\n".join(["Own words here", *MENU, line])), lines, "https://x.in/new"))


def test_a_few_files_that_share_lines_have_no_furniture():
    assert site(n=8) == {}


def test_the_phone_copy_of_a_block_goes_but_equal_rates_under_another_heading_stay():
    text = ("## Regular\nApply at any branch near you with your documents\n1 year | 7.25%\n"
            "## Senior\nApply at any branch near you with your documents\n1 year | 7.25%")
    c = k.clean(blocks(text))
    assert texts(c).count("1 year | 7.25%") == 2 and len(c.removed) == 1 and c.removed[0][1] == "said twice"


def test_long_clauses_that_start_alike_are_different_lines():
    start = "The Borrower hereby irrevocably agrees and accepts that " + "any communication sent by the Bank " * 8
    c = k.clean(blocks(f"{start} by SMS is valid.\n\n{start} by post is valid."))
    assert len(c.blocks) == 2 and not c.removed


def test_every_removed_line_is_reported_with_a_reason():
    c = k.clean(blocks("\n".join(["One", *MENU])), site(), "https://x.in/new")
    assert [t for t, _ in c.removed] == MENU and {w for _, w in c.removed} == {"on many pages"}
    assert c.report()["words_removed"] == sum(len(m.split()) for m in MENU)


def test_a_page_whose_only_line_is_its_heading_keeps_it():
    assert chunk_blocks(k.clean(blocks("## Unclaimed amounts\nUnclaimed amounts")).blocks, "T")


# ── reading ──

def test_lines_stay_apart_and_wrapped_sentences_are_joined():
    b = blocks("Tenure: 1 year | Rate: 7.25%\nTenure: 2 years | Rate: 7.60%\n\n"
               "This sentence was wrapped by the program that wrote the file at\nabout seventy letters a line.")
    assert [x.text for x in b] == ["Tenure: 1 year | Rate: 7.25%", "Tenure: 2 years | Rate: 7.60%",
                                   "This sentence was wrapped by the program that wrote the file at about seventy letters a line."]


def test_a_markdown_table_is_a_table():
    b = blocks("| Card | Fee |\n|---|---|\n| Zenith | ₹4,999 |")
    assert b[0].kind == "table" and "Fee: ₹4,999" in chunk_blocks(b, "T")[0].text


def test_a_line_longer_than_a_passage_is_cut_at_sentences_and_nothing_is_lost():
    text = " ".join(f"Clause {i} says something about the loan." for i in range(200))
    out = chunk_blocks([Block("para", text)], "T", 180, 260)
    assert all(c.word_count <= 260 for c in out) and " ".join(c.text for c in out).split() == text.split()


def test_header_lines_are_read_only_at_the_top():
    meta, body = k.split_header("URL: https://x.in/a\nTitle: A page\nType: faq\nCrawled: 2026\n\nTitle: not this")
    assert meta["url"] == "https://x.in/a" and meta["type"] == "faq" and body.strip() == "Title: not this"
    assert k.split_header("Type: savings\nmore text")[0] == {}


@pytest.mark.parametrize("data", ["खाता कैसे खोलें".encode(), "கணக்கு".encode() + b"\0", "é £".encode("cp1252"), "plain".encode("utf-16"),
                                  b"letters lost: con\0rma\0on"])
def test_text_in_any_script_or_encoding_is_accepted(data):
    assert detect_type("page.txt", data) == "txt"  # 21 website files were refused for one stray character


def test_an_unknown_ending_is_read_as_text_but_a_binary_is_refused():
    assert detect_type("notes.log", b"hello there") == "txt"
    for name, data in (("a.pdf", b"MZ\x90\x00"), ("photo.png", b"\x89PNG\r\n"), ("x.bin", bytes(range(256)))):
        with pytest.raises(DocumentError):
            detect_type(name, data)


def test_html_keeps_text_and_tables_and_drops_scripts(tmp_path):
    p = tmp_path / "a.html"
    p.write_text("<html><head><title>T</title><script>var a=1</script></head><body><nav>Menu</nav><h1>Lockers</h1><p>Small <b>and</b> large."
                 "</p><table><tr><th>Size</th><th>Rent</th></tr><tr><td>Small</td><td>₹2,000</td></tr></table></body></html>", encoding="utf-8")
    b = HtmlParser().parse(p, {}).blocks
    assert [x.kind for x in b] == ["heading", "para", "table"] and b[1].text == "Small and large." and b[2].rows[1] == ["Small", "₹2,000"]


def test_powerpoint_and_json(tmp_path):
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    with zipfile.ZipFile(tmp_path / "d.pptx", "w") as z:
        z.writestr("ppt/slides/slide1.xml", f"<s {a}><a:p><a:t>Gold loan</a:t></a:p><a:p><a:t>Up to 75% of value</a:t></a:p></s>")
    assert [b.text for b in PptxParser().parse(tmp_path / "d.pptx", {}).blocks] == ["Gold loan", "Up to 75% of value"]
    (tmp_path / "a.json").write_text(json.dumps({"fees": [{"card": "Zenith", "fee": 4999}]}), encoding="utf-8")
    assert "card: Zenith | fee: 4999" in [b.text for b in JsonParser().parse(tmp_path / "a.json", {}).blocks]


# ── asking a person, kinds, dates, names ──

def test_only_unreadable_text_and_lists_of_people_need_a_person():
    ask = lambda text, lost=0.0: k.why_hold(blocks(text), k.clean(blocks(text)), lost)  # noqa: E731
    assert "can't be read" in ask("( C e r ) o . r t i f i c a t e o f d e p o s i t")
    assert "can't be read" in ask("some words", 0.2)
    assert "list of people" in ask("\n".join(f"Agent {i} 98{i:08d}" for i in range(40)))
    assert not ask("खाता खोलने के लिए शाखा में आएँ और अपने साथ के वाई सी के कागज़ लाएँ")
    assert not ask("Call 1800 1200 1200 or 9876543210 for help")


def test_kind_comes_from_the_file_then_its_address_then_its_title():
    assert k.kind_of("https://x.in/personal/fd", "Rates of FD", "Blog") == "article"
    assert k.kind_of("https://x.in/blogs/fd-interest-rates", "FD interest rates") in ("article", "rate_card")
    assert k.kind_of("docs/Schedule-of-charges.pdf", "English") == "schedule_of_charges"
    assert k.kind_of("a.pdf", "Bank lockers") == "product_guide"


def test_low_weight_is_never_zero_and_an_ended_offer_ranks_lowest():
    assert all(x["weight"] > 0 for x in k.config()["kinds"])
    assert k.weight_of("offer", {"offer_until": "2020-01-01"}, date(2026, 12, 23)) < k.weight_of("offer", {"offer_until": "2099-01-01"}, date(2026, 12, 23))


def test_dates():
    today = date(2026, 12, 23)
    assert k.valid_from("rate_card", "Rates w.e.f. 16 th December, 2026 (earlier: w.e.f. 1st April 2026)", today) == date(2026, 12, 16)
    assert k.valid_from("article", "w.e.f. 16 December 2026", today) is None
    assert k.offer_until("offer", "The offer is valid till 20 August 2025.") == date(2025, 8, 20)


def test_a_name_that_says_nothing_is_replaced():
    assert k.best_title("English", "https://x.in/notice-board/cheque-policy/English.pdf") == "Cheque policy"
    assert k.best_title("Offer TNC", "https://x.in/campaign/amazon-voucher", 70) == "Amazon voucher"
    assert k.best_title("20215", "https://x.in/fees/AU-Current-Account-Maximum_20215-new.pdf").startswith("AU Current Account Maximum")
    assert k.best_title("खाता", "https://x.in/hi/account") == "खाता"
    assert k.best_title("Bank lockers | AU Bank", "https://x.in/lockers") == "Bank lockers"
