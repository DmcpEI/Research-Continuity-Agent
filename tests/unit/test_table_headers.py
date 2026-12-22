"""A table's stacked header is replaced by one line, or left as it was when its layout is unclear."""

import re

import pytest

from rca.extractors.pdf_extractor import PDFExtractor
from rca.extractors.table_headers import _number_cells, _Word, with_table_headers
from tests.pdf_fixtures import make_pdf, make_table_pdf

# Method | Partial Success Rates (FindObj, Pick, FindRex) | Overall SR | Step, as in a real paper
COLUMNS = [160, 220, 280, 350, 420]
HEADER = [
    (170, 700, "Partial Success Rates"),
    (350, 700, "Overall"),
    (40, 694, "Method"),
    (420, 694, "Step"),
    (160, 686, "FindObj"),
    (220, 686, "Pick"),
    (280, 686, "FindRex"),
    (350, 686, "SR"),
]
RULES = [(40, 450, 714), (158, 320, 697), (40, 450, 682)]
EXPECTED = (
    "Columns: Method | FindObj Partial Success Rates | Pick Partial Success Rates"
    " | FindRex Partial Success Rates | Overall SR | Step"
)


def rows(*numbers: str, columns=COLUMNS, top: float = 670) -> list[tuple[float, float, str]]:
    words = []
    for index, line in enumerate(numbers):
        name, *cells = line.split()
        y = top - 14 * index
        words.append((40, y, name))
        words += [(x, y, cell) for x, cell in zip(columns, cells)]
    return words


BODY = rows("Alpha 49.2 42.8 19.6 9.2 100", "Beta 50.1 43.9 20.7 10.3 200")


def content(tmp_path, words, rules=RULES, vertical=(), shades=()) -> str:
    path = tmp_path / "table.pdf"
    path.write_bytes(make_table_pdf(words, rules, vertical, shades))
    return PDFExtractor().extract(path)["content"]


def test_a_stacked_header_becomes_one_line_above_the_first_row(tmp_path) -> None:
    # The broken lines go: with both headers there, the model still read the broken one.
    lines = content(tmp_path, HEADER + BODY).split("\n")

    assert lines[0] == EXPECTED
    assert lines[1].split() == "Alpha 49.2 42.8 19.6 9.2 100".split()
    assert len(lines) == 3


def test_a_line_with_a_word_the_new_header_lacks_is_kept(tmp_path) -> None:
    # A caption's last word shares a line with "Method" and "Step", but stands above the top rule.
    lines = ["the arm. Method Step", "SR FindObj Pick FindRex", "Alpha 1.1 2.2 3.3 4.4 5.5"]
    lines.append("Beta 1.1 2.2 3.3 4.4 5.5")
    at = {"the": (40, 730), "arm.": (60, 730), "Method": (40, 700), "Step": (420, 700)}
    at |= {"SR": (350, 686), "FindObj": (160, 686), "Pick": (220, 686)}
    at |= {"FindRex": (280, 686), "Alpha": (40, 670), "Beta": (40, 656)}
    text = "\n".join(lines)
    boxes = {}
    for match in re.finditer(r"\S+", text):
        row = text.count("\n", 0, match.start())
        x, y = at.get(match[0]) or (COLUMNS[int(match[0][0]) - 1], 670 - 14 * (row - 2))
        for index in range(match.start(), match.end()):
            left = x + 5 * (index - match.start())
            boxes[index] = (left, y, left + 5, y + 8)

    new = with_table_headers(text, boxes.__getitem__, lambda: [(40, 450, 714), (40, 450, 682)])

    header = "Columns: Method | FindObj | Pick | FindRex | SR | Step"
    assert new.split("\n") == [lines[0], header, *lines[2:]]


def test_a_page_with_a_new_header_loses_no_word(tmp_path) -> None:
    extra = [(40, 742, "Results on the arm"), (220, 676, "Models"), (40, 600, "Prose after it.")]
    body = rows("Alpha 49.2 42.8 19.6 9.2 100", "Beta 50.1 43.9 20.7 10.3 200", top=660)

    before = content(tmp_path, HEADER + extra + body, rules=[])
    after = content(tmp_path, HEADER + extra + body)

    assert EXPECTED in after and "Columns:" not in before
    assert set(before.split()) <= set(after.split())


def test_a_section_and_the_content_hold_the_same_text(tmp_path) -> None:
    path = tmp_path / "table.pdf"
    path.write_bytes(make_table_pdf(HEADER + BODY, RULES))

    payload = PDFExtractor().extract(path)

    assert payload["sections"][0]["text"] == payload["content"]


def test_a_group_name_without_a_rule_covers_the_columns_it_is_centred_on(tmp_path) -> None:
    # Two groups of two, "SFT" and "RL" under both: the names only differ with their group.
    header = [
        (182, 700, "Success"),
        (304, 700, "Length"),
        (40, 686, "Method"),
        (160, 686, "SFT"),
        (220, 686, "RL"),
        (280, 686, "SFT"),
        (340, 686, "RL"),
    ]
    body = rows(
        "Alpha 49.2 42.8 19.6 9.22", "Beta 50.1 43.9 20.7 10.3", columns=[160, 220, 280, 340]
    )

    text = content(tmp_path, header + body, [(40, 380, 714), (40, 380, 682)])

    assert "Columns: Method | SFT Success | RL Success | SFT Length | RL Length" in text


def test_a_one_line_header_is_left_alone(tmp_path) -> None:
    header = [(40, 690, "Method")] + [(x, 690, f"C{x}") for x in COLUMNS]

    assert "Columns:" not in content(tmp_path, header + BODY)


@pytest.mark.parametrize(
    "header",
    [
        pytest.param([w for w in HEADER if w[2] != "Step"], id="a column without a name"),
        pytest.param(
            [(x, y, "Pick" if t == "FindObj" else t) for x, y, t in HEADER], id="equal names"
        ),
        pytest.param([*HEADER, (242, 686, "12.34")], id="numbers in the header"),
    ],
)
def test_a_doubtful_header_adds_nothing(tmp_path, header) -> None:
    assert "Columns:" not in content(tmp_path, header + BODY)


def test_a_section_heading_under_the_header_is_no_column_name(tmp_path) -> None:
    text = content(
        tmp_path,
        [*HEADER, (220, 684 - 8, "Models")]
        + rows("Alpha 49.2 42.8 19.6 9.2 100", "Beta 50.1 43.9 20.7 10.3 200", top=660),
    )

    assert EXPECTED in text
    assert "Models |" not in text


def test_a_change_in_brackets_belongs_to_the_number_before_it(tmp_path) -> None:
    body = []
    for x, y, text in BODY:
        body.append((x, y, text))
        if x == 220:
            body.append((242, y, "(+5%)"))

    assert EXPECTED in content(tmp_path, HEADER + body)


@pytest.mark.parametrize("cell", ["0 → 15", "60.0↑5.7", "48.3±0.8", "48.3 ± 0.8", "48.3 %"])
def test_a_cell_of_two_numbers_is_one_column(cell) -> None:
    # Helvetica has no arrow, so the line is read directly rather than from a PDF.
    words = [_Word(text, 0, 0) for text in f"Alpha 7.1 {cell} 9.2".split()]

    assert len(_number_cells(words)) == 3


@pytest.mark.parametrize("x", [250, 226])
def test_a_title_over_two_groups_adds_nothing(tmp_path, x) -> None:
    # "Rate" is centred over both groups, and as well over the two columns in the middle; a bit to
    # the left it stands over one column only. Neither may get the name alone.
    header = [
        (x, 712, "Rate"),
        (176, 700, "Seen"),
        (292, 700, "Unseen"),
        (40, 686, "Method"),
        (160, 686, "SFT"),
        (220, 686, "RL"),
        (280, 686, "SFT"),
        (340, 686, "RL"),
    ]
    body = rows(
        "Alpha 49.2 42.8 19.6 9.22", "Beta 50.1 43.9 20.7 10.3", columns=[160, 220, 280, 340]
    )
    rules = [(40, 380, 724), (158, 250, 697), (278, 370, 697), (40, 380, 682)]

    assert "Columns:" not in content(tmp_path, header + body, rules)


def test_a_group_never_takes_a_column_of_the_group_before_it(tmp_path) -> None:
    # "Unseen objects" stands a bit left of its four columns: with the last one of "Seen" it is
    # centred as well.
    columns = [160 + 50 * n for n in range(8)]
    header = [(233, 700, "Seen"), (398, 700, "Unseen objects"), (40, 686, "Method")]
    header += [(x, 686, name) for x, name in zip(columns, "abcdabcd")]
    body = rows(*(f"{name} " + "49.2 " * 8 for name in ("Alpha", "Beta")), columns=columns)

    text = content(tmp_path, header + body, [(40, 530, 714), (40, 530, 682)])

    names = [f"{name} {group}" for group in ("Seen", "Unseen objects") for name in "abcd"]
    assert f"Columns: Method | {' | '.join(names)}" in text


def test_a_group_name_also_covers_a_column_whose_own_name_takes_two_lines(tmp_path) -> None:
    columns = [160, 200, 262]
    header = [(186, 712, "Success Rate (%)"), (163, 698, "Avg"), (40, 686, "Method")]
    header += [(x, 686, name) for x, name in zip(columns, ["all", "ops", "lib"])]
    body = rows("Alpha 49.2 42.8 19.6", "Beta 50.1 43.9 20.7", columns=columns)

    text = content(tmp_path, header + body, [(40, 290, 724), (40, 290, 682)])

    group = "Success Rate (%)"
    assert f"Columns: Method | Avg all {group} | ops {group} | lib {group}" in text


THREE = [160, 220, 280]
THREE_BODY = rows("Alpha 49.2 42.8 19.6", "Beta 50.1 43.9 20.7", columns=THREE)
THREE_RULES = [(40, 310, 714), (40, 310, 682)]


def test_a_group_name_over_its_middle_column_only_adds_nothing(tmp_path) -> None:
    # "Rate" stands over Pick alone, so it may name one column or all three.
    header = [(40, 686, "Method"), (220, 700, "Rate")]
    header += [(x, 686, name) for x, name in zip(THREE, ["Find", "Pick", "Place"])]

    assert "Columns:" not in content(tmp_path, header + THREE_BODY, THREE_RULES)


def test_a_name_that_could_cover_two_columns_or_all_adds_nothing(tmp_path) -> None:
    # "MNLI" is centred over m and mm, and as well over all four columns; H and T stand on a line
    # between, so both readings fit, and real tables are split on which is right.
    header = [
        (238, 700, "MNLI"),
        (40, 693, "Method"),
        (165, 693, "H"),
        (345, 693, "T"),
        (225, 686, "m"),
        (283, 686, "mm"),
    ]
    body = rows(
        "Alpha 49.2 42.8 19.6 9.22", "Beta 50.1 43.9 20.7 10.3", columns=[160, 220, 280, 340]
    )

    assert "Columns:" not in content(tmp_path, header + body, [(40, 380, 714), (40, 380, 682)])


def test_vertical_names_add_nothing(tmp_path) -> None:
    # PDFium reads them in fragments, in the wrong order.
    header = [(40, 686, "Method"), (200, 740, "Success Rate")]
    header += [(x + 4, 686, name) for x, name in zip(THREE, ["Finding", "Picking", "Placing"])]
    rules = [(40, 310, 754), (158, 310, 735), (40, 310, 682)]

    assert "Finding Success Rate" in content(tmp_path, header + THREE_BODY, rules)
    names = ("Finding", "Picking", "Placing")
    assert "Columns:" not in content(tmp_path, header + THREE_BODY, rules, vertical=names)


def test_rules_that_would_give_one_column_two_groups_add_nothing(tmp_path) -> None:
    header = [(165, 700, "Seen"), (260, 700, "Unseen"), (40, 686, "Method")]
    header += [(x, 686, name) for x, name in zip(THREE, ["Find", "Pick", "Place"])]

    text = content(tmp_path, header + THREE_BODY, [*THREE_RULES, (158, 242, 697), (218, 305, 696)])

    assert "Columns:" not in text


def test_a_rule_drawn_in_pieces_counts_as_one(tmp_path) -> None:
    pieces = [(40, 150, 714), (150, 310, 714), (310, 450, 714), RULES[1]]
    pieces += [(40, 150, 682), (150, 310, 682), (310, 450, 682)]

    assert EXPECTED in content(tmp_path, HEADER + BODY, pieces)


@pytest.mark.parametrize(
    "above",
    ["Table 3: Results per task", "(b) Results on the arm", "The arm was reset by hand."],
)
def test_text_above_the_table_is_not_part_of_its_header(tmp_path, above) -> None:
    text = content(tmp_path, [(150, 716, above), *HEADER, *BODY], [RULES[1], RULES[2]])

    assert EXPECTED in text


def test_rows_the_number_pattern_misses_are_not_a_header(tmp_path) -> None:
    missed = [(40, 700, "Gamma"), (40, 686, "Delta")]
    missed += [(x, 700, cell) for x, cell in zip(THREE, ["20.1", "FAIL", "17.2"])]
    missed += [(x, 686, cell) for x, cell in zip(THREE, ["33.1", "30.4", "FAIL"])]

    assert "Columns:" not in content(tmp_path, missed + THREE_BODY, THREE_RULES)


def test_two_tables_side_by_side_add_nothing(tmp_path) -> None:
    left = [(x, y, "Name") for x in (40, 76, 112) for y in (686, 700, 712)]
    header = left + [(x, 700, "Rate") for x in THREE]
    header += [(x, 686, name) for x, name in zip(THREE, ["Find", "Pick", "Place"])]

    assert "Rate Find" in content(tmp_path, header[1:] + THREE_BODY, THREE_RULES)
    assert "Columns:" not in content(tmp_path, header + THREE_BODY, THREE_RULES)


def test_a_caption_above_the_top_rule_is_not_the_header(tmp_path) -> None:
    # "Table A5" is no caption the pattern knows. It has more rules below it than the header has,
    # and used to win over it: precision was called "POS".
    caption = [(40, 742, "Bodo Evaluation"), (160, 742, "POS"), (220, 742, "PARALLEL")]
    caption += [(280, 742, "HEALTH"), (350, 742, "for"), (420, 742, "all"), (40, 730, "Table A5:")]
    one_line = [(40, 690, "Method")] + [(x, 690, f"C{x}") for x in COLUMNS]

    assert "Columns:" not in content(tmp_path, caption + one_line + BODY)
    assert EXPECTED in content(tmp_path, caption + HEADER + BODY)


def test_words_without_a_rule_below_them_add_nothing(tmp_path) -> None:
    # They may be the header, or rows of settings whose values are not plain numbers.
    settings = [(40, 700, "Optimizer"), (40, 686, "Rate")]
    settings += [(x, 700, name) for x, name in zip(THREE, ["Adam", "SGD", "Lion"])]
    settings += [(x, 686, rate) for x, rate in zip(THREE, ["7E-2", "8E-2", "3E-4"])]
    names = [(x, 726, f"Run{n}") for n, x in enumerate(THREE)]

    text = content(tmp_path, [*names, *settings, *THREE_BODY], [(40, 310, 740), (40, 310, 714)])

    assert "Columns:" not in text
    assert "Columns:" not in content(tmp_path, HEADER + BODY, RULES[:2])


def test_a_row_of_missing_values_is_not_part_of_the_header(tmp_path) -> None:
    row = [(40, 686, "Gamma"), (160, 686, "All"), (220, 686, "N/A"), (280, 686, "None")]

    assert "Columns:" not in content(tmp_path, THREE_TOP + row + THREE_BODY, THREE_RULES)


def test_the_new_header_stands_above_a_first_row_with_an_empty_cell(tmp_path) -> None:
    # "Gamma" has two numbers, so the rows counted start at Alpha; it is still under the header.
    gamma = [(40, 670, "Gamma"), (160, 670, "31.2"), (220, 670, "12.5"), (280, 670, "N/A")]
    body = rows("Alpha 49.2 42.8 19.6", "Beta 50.1 43.9 20.7", columns=THREE, top=656)

    lines = content(tmp_path, [*THREE_TOP, *THREE_HEADER, *gamma, *body], THREE_RULES).split("\n")

    assert lines[0] == THREE_EXPECTED
    assert [line.split()[0] for line in lines[1:]] == ["Gamma", "Alpha", "Beta"]


def test_two_touching_names_with_names_beneath_are_not_a_group(tmp_path) -> None:
    # "Peaks" and "Model" are each centred over their own column, 3 points apart.
    columns = [160, 191, 280]
    header = [(156, 700, "Peaks"), (187, 700, "Model"), (280, 700, "Low"), (40, 686, "Method")]
    header += [(x, 686, name) for x, name in zip(columns, ["Mem", "Size", "Bits"])]
    body = rows("Alpha 49.2 42.8 19.6", "Beta 50.1 43.9 20.7", columns=columns)

    assert "Columns:" not in content(tmp_path, header + body, THREE_RULES)


def test_a_heading_that_starts_over_the_row_names_is_not_a_group(tmp_path) -> None:
    heading = (142, 700, "Morpheme-level one-best scores found")
    header = [heading, *THREE_HEADER]

    assert "Columns:" not in content(tmp_path, header + THREE_BODY, THREE_RULES)


def test_two_tables_of_whole_numbers_side_by_side_add_nothing(tmp_path) -> None:
    body = []
    for x, y, text in THREE_BODY:
        body.append((x, y, text))
        if x == 40:
            body += [(75, y, "12"), (95, y, "34"), (125, y, "Run")]

    assert "Columns:" not in content(tmp_path, THREE_TOP + THREE_HEADER + body, THREE_RULES)


def test_two_names_that_nearly_touch_are_not_a_group(tmp_path) -> None:
    # "DINO" ends 4 points before "CLIP" and neither has a name beneath it.
    header = [(170, 700, "Seen"), (290, 700, "Unseen"), (40, 686, "Method"), (160, 686, "CLIP")]
    header += [(207, 686, "DINO"), (236, 686, "CLIP"), (300, 686, "DINO")]
    body = rows(
        "Alpha 49.2 42.8 19.6 9.22", "Beta 50.1 43.9 20.7 10.3", columns=[160, 214, 246, 300]
    )
    rules = [(40, 330, 714), (158, 235, 697), (240, 330, 697), (40, 330, 682)]

    assert "Columns:" not in content(tmp_path, header + body, rules)


@pytest.mark.parametrize("missed", ["80.0(-10.8)", "-0.017 NO", "n/a", "12.1 / 3 all"])
def test_a_value_left_of_the_counted_columns_adds_nothing(tmp_path, missed) -> None:
    # The line would have fewer names than the row has numbers, and nothing would say so.
    header = [*HEADER, (95, 694, "Shots")]
    body = []
    for x, y, text in BODY:
        body.append((x, y, text))
        if x == 40:
            body.append((85, y, missed))

    assert "Columns:" not in content(tmp_path, header + body)
    assert "Columns: Method Shots | " in content(tmp_path, header + BODY)


def test_a_first_column_of_numbers_gets_no_empty_name_before_it(tmp_path) -> None:
    header = [(x, y, "Epoch" if text == "Method" else text) for x, y, text in HEADER]
    body = [(x, y, "10" if x == 40 else text) for x, y, text in BODY]

    text = content(tmp_path, header + body)

    assert EXPECTED.replace("Method", "Epoch") in text
    assert "(row)" not in text


def test_rows_with_names_but_no_header_over_them_say_so(tmp_path) -> None:
    header = [word for word in HEADER if word[2] != "Method"]

    assert EXPECTED.replace("Method", "(row)") in content(tmp_path, header + BODY)


def test_a_group_name_off_centre_beside_an_unnamed_column_adds_nothing(tmp_path) -> None:
    # The name stands over Find and Pick, but 8 points right of their middle: Place may be under it.
    header = [(177, 700, "Success Rates"), (40, 686, "Method")]
    header += [
        (x, 686, name) for x, name in zip([160, 220, 280, 340], ["Find", "Pick", "Place", "Go"])
    ]
    body = rows(
        "Alpha 49.2 42.8 19.6 9.22", "Beta 50.1 43.9 20.7 10.3", columns=[160, 220, 280, 340]
    )
    rules = [(40, 380, 714), (40, 380, 682)]

    assert "Columns:" not in content(tmp_path, header + body, rules)


THREE_HEADER = [(40, 686, "Method"), (160, 686, "Find"), (220, 686, "Pick"), (280, 686, "Place")]
THREE_TOP = [(160, 700, "Max"), (220, 700, "Big"), (280, 700, "Low")]
THREE_EXPECTED = "Columns: Method | Max Find | Big Pick | Low Place"


def test_a_shaded_box_is_not_a_rule(tmp_path) -> None:
    header = THREE_TOP + THREE_HEADER

    assert THREE_EXPECTED in content(tmp_path, header + THREE_BODY, THREE_RULES)
    assert "Columns:" not in content(
        tmp_path, header + THREE_BODY, rules=[], shades=[(40, 310, 682, 32)]
    )


@pytest.mark.parametrize("left, right", [(110, 310), (40, 250)])
def test_a_rule_over_part_of_the_table_is_not_its_top_rule(tmp_path, left, right) -> None:
    rules = [(left, right, 714), (left, right, 682)]

    assert "Columns:" not in content(tmp_path, THREE_TOP + THREE_HEADER + THREE_BODY, rules)


@pytest.mark.parametrize("x, y", [(5, 686), (380, 693)])
def test_a_word_beside_the_table_adds_nothing(tmp_path, x, y) -> None:
    # Text of the next column of the page, or a name for a column the rows do not show.
    header = [*THREE_TOP, *THREE_HEADER, (x, y, "Extra")]

    assert "Columns:" not in content(tmp_path, header + THREE_BODY, THREE_RULES)


def test_a_row_with_an_empty_cell_is_not_part_of_the_header(tmp_path) -> None:
    names = [(x, 700, name) for x, name in zip(COLUMNS, ["Find", "Pick", "Place", "SR", "Step"])]
    row = [(40, 686, "Gamma")] + [
        (x, 686, n) for x, n in zip(COLUMNS[1:], ["48", "41", "18", "19"])
    ]

    text = content(tmp_path, [(40, 700, "Method"), *names, *row, *BODY], [RULES[0], RULES[2]])

    assert "Columns:" not in text


def test_a_line_of_prose_is_not_part_of_the_header(tmp_path) -> None:
    prose = (165, 700, "if a is 1 or 2 it is as if b is 0 or 1")

    assert "Columns:" not in content(tmp_path, [prose, *THREE_HEADER, *THREE_BODY], THREE_RULES)


def test_a_name_beside_its_column_belongs_to_the_nearest(tmp_path) -> None:
    # "m" stands in the gap after Find, too far from the middle of the gap to name Pick as well.
    header = [(183, 700, "m"), *THREE_TOP[1:], *THREE_HEADER]

    text = content(tmp_path, header + THREE_BODY, THREE_RULES)

    assert "Columns: Method | m Find | Big Pick | Low Place" in text


def test_nested_groups_are_named_from_the_nearest_up(tmp_path) -> None:
    columns = [160, 220, 280, 340]
    header = [(235, 712, "Success"), (190, 700, "Seen"), (305, 700, "Unseen"), (40, 686, "Method")]
    header += [(x, 686, name) for x, name in zip(columns, ["SFT", "RL", "SFT", "RL"])]
    body = rows("Alpha 49.2 42.8 19.6 9.22", "Beta 50.1 43.9 20.7 10.3", columns=columns)
    rules = [(40, 380, 724), (158, 362, 709), (158, 245, 697), (278, 362, 697), (40, 380, 682)]

    text = content(tmp_path, header + body, rules)

    names = "SFT Seen Success | RL Seen Success | SFT Unseen Success | RL Unseen Success"
    assert f"Columns: Method | {names}" in text


def test_every_table_on_a_page_gets_its_own_header(tmp_path) -> None:
    down = [(x, y - 200, text) for x, y, text in HEADER + BODY]
    down = [(x, y, "Speed" if text == "Overall" else text) for x, y, text in down]
    rules = RULES + [(left, right, y - 200) for left, right, y in RULES]

    lines = content(tmp_path, HEADER + BODY + down, rules).split("\n")

    found = [index for index, line in enumerate(lines) if line.startswith("Columns:")]
    assert [lines[index] for index in found] == [EXPECTED, EXPECTED.replace("Overall", "Speed")]
    assert all(lines[index + 1].startswith("Alpha") for index in found)


def test_a_page_whose_text_is_shorter_than_its_characters_reads_as_before(
    tmp_path, monkeypatch
) -> None:
    # Every offset after the missing character would point at the wrong box.
    import pypdfium2 as pdfium

    before = content(tmp_path, HEADER + BODY, rules=[])
    whole = pdfium.PdfTextPage.get_text_range
    monkeypatch.setattr(pdfium.PdfTextPage, "get_text_range", lambda page: whole(page)[1:])

    assert content(tmp_path, HEADER + BODY) == before[1:]


def test_a_character_without_a_box_does_not_fail_the_paper(tmp_path, monkeypatch) -> None:
    import pypdfium2 as pdfium

    def broken(page, index):
        raise pdfium.PdfiumError("no box")

    before = content(tmp_path, HEADER + BODY, rules=[])
    monkeypatch.setattr(pdfium.PdfTextPage, "get_charbox", broken)

    assert content(tmp_path, HEADER + BODY) == before


def test_a_header_over_the_length_limit_is_not_added(tmp_path, monkeypatch) -> None:
    limit = "rca.extractors.table_headers.MAX_LINE"

    monkeypatch.setattr(limit, len(EXPECTED))
    assert EXPECTED in content(tmp_path, HEADER + BODY)
    monkeypatch.setattr(limit, len(EXPECTED) - 1)
    assert "Columns:" not in content(tmp_path, HEADER + BODY)


@pytest.mark.parametrize("text", ["No table here.", "1 2 3", "", None])
def test_pages_without_a_table_read_as_before(tmp_path, text) -> None:
    path = tmp_path / "plain.pdf"
    path.write_bytes(make_pdf([text]))

    assert PDFExtractor().extract(path)["content"] == (text or "")
