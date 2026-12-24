"""Each number of a table's rows gets its column's name, from the passage or the ones before."""

import time

import pytest

from rca.retrieval.table_rows import MAX_BACK, MAX_SHOWN, with_column_names

HEADER = "Method PSNR SSIM LPIPS"
ROWS = [f"Model{name} 2{i}.10 0.8{i} 0.1{i}" for i, name in enumerate("ABCDEFGH")]
NAMED = [
    f"Model{n}: PSNR = 2{i}.10, SSIM = 0.8{i}, LPIPS = 0.1{i}" for i, n in enumerate("ABCDEFGH")
]


def table(*lines: str) -> str:
    return "\n".join(lines)


def test_each_number_gets_the_name_from_the_header_in_the_passage_before() -> None:
    before = table("We compare on three scenes.", HEADER, *ROWS[:3])
    text = table(*ROWS[3:6], "Table 2: Results.", "Prose with 3 robots.")

    assert with_column_names(text, [before]) == table(
        *NAMED[3:6], "Table 2: Results.", "Prose with 3 robots."
    )


def test_a_passage_that_overlaps_the_one_before_starts_where_it_did() -> None:
    before = table("We compare on three scenes.", HEADER, *ROWS[:4])
    text = table(ROWS[2][9:], *ROWS[3:6])  # starts in the middle of a row

    assert with_column_names(text, [before]) == table(ROWS[2][9:], *NAMED[3:6])


def test_a_header_cut_by_the_passage_edge_is_read_whole() -> None:
    before = table("We compare on three scenes.", HEADER)

    assert with_column_names(table(HEADER[12:], *ROWS[:4]), [before]) == table(
        HEADER[12:], *NAMED[:4]
    )


def test_the_overlap_is_not_read_as_two_lines() -> None:
    # Read twice, the row cut at the edge is a stray line; three of them would end the table.
    before = table("We compare on three scenes.", HEADER, "Supervised", "Zero-shot", *ROWS[:2])
    text = table(ROWS[0][3:], *ROWS[1:4])

    assert with_column_names(text, [before]) == table(ROWS[0][3:], *NAMED[1:4])


def test_a_passage_that_starts_with_an_empty_line_keeps_it() -> None:
    before = table("Intro.", HEADER, *ROWS[:3])

    assert with_column_names(table("", *ROWS[2:]), [before]) == table("", *NAMED[2:])


def test_a_row_without_a_name_gets_the_names_alone() -> None:
    before = table("Intro.", HEADER, *ROWS[:3])

    shown = with_column_names(table("29.10 0.89 0.19", *ROWS[3:]), [before])

    assert shown and shown.startswith("PSNR = 29.10, SSIM = 0.89, LPIPS = 0.19\n")


def test_names_do_not_pass_a_caption_into_the_next_table() -> None:
    # The second table's header is not one we can read, so its rows would look like more of the first.
    before = table("Intro.", HEADER, *ROWS[:3])
    second = table("Table 2: Speed.", "Method Dataset FPS Params", *ROWS[5:])

    assert with_column_names(table(*ROWS[3:5], second), [before]) == table(*NAMED[3:5], second)
    unread = table(HEADER, *ROWS[:3], "Table 2: Speed.", "Method Dataset FPS Params", ROWS[4])
    assert with_column_names(table(*ROWS[5:]), [table("Intro.", unread)]) is None


def test_rows_under_a_header_in_the_same_passage_get_its_names() -> None:
    # Step 44: with the header in front of it the model still miscounts the columns.
    text = table("We compare on three scenes.", HEADER, *ROWS[:3], "Table 2: Results.")

    named = table("We compare on three scenes.", HEADER, *NAMED[:3], "Table 2: Results.")
    assert with_column_names(text, []) == named


def test_the_passages_before_do_not_name_rows_that_have_a_header() -> None:
    before = table("Model Accuracy Recall F1", *ROWS[:4], "Some prose between the two tables.")

    assert with_column_names(table(HEADER, *ROWS[4:]), [before]) == table(HEADER, *NAMED[4:])


def test_every_table_in_a_passage_gets_its_own_names() -> None:
    before = table("Intro.", HEADER, *ROWS[:3])
    second = "Model Accuracy Recall Precision"

    shown = with_column_names(table(*ROWS[3:5], second, *ROWS[5:]), [before])

    renamed = [r.replace("PSNR", "Accuracy").replace("SSIM", "Recall") for r in NAMED[5:]]
    renamed = [r.replace("LPIPS", "Precision") for r in renamed]
    assert shown == table(*NAMED[3:5], second, *renamed)


def test_rows_without_a_header_look_back_although_a_later_table_has_one() -> None:
    before = table("Intro.", HEADER, *ROWS[:3])
    later = table("Table 2: Speed.", "Model BLEU chrF", "A 21 41", "B 22 42", "C 23 43")

    shown = with_column_names(table(*ROWS[3:5], later), [before])

    assert shown and shown.startswith(table(*NAMED[3:5], "Table 2: Speed.", "Model BLEU chrF"))
    assert shown.endswith(
        table("A: BLEU = 21, chrF = 41", "B: BLEU = 22, chrF = 42", "C: BLEU = 23, chrF = 43")
    )
    # Nothing further up fits: the later table still gets its names.
    alone = with_column_names(table(*ROWS[3:5], later), ["Prose only."])
    assert alone and alone.startswith(table(*ROWS[3:5])) and "A: BLEU = 21" in alone


def test_a_long_table_is_followed_back_over_several_passages() -> None:
    assert MAX_BACK == 3
    passages = [table(*ROWS[:4])] * 2 + [table("Intro text.", HEADER, *ROWS[:4])]

    assert with_column_names(table(*ROWS[4:]), passages) == table(*NAMED[4:])
    assert with_column_names(table(*ROWS[4:]), [table(*ROWS[:4]), *passages]) is None


def test_a_header_that_starts_in_yet_another_passage_is_read_whole() -> None:
    header = "Method PSNR (dB) SSIM (higher) LPIPS (lower)"
    nearest, further = table(header[20:], *ROWS[:4]), table("Intro text.", header[:32])

    shown = with_column_names(table(*ROWS[4:]), [nearest, further])

    assert shown and shown.startswith("ModelE: PSNR (dB) = 24.10, SSIM (higher) = 0.84,")


def test_the_header_nearest_to_the_rows_wins() -> None:
    before = table("Intro.", HEADER, *ROWS[:3], "Method Accuracy Recall Precision", *ROWS[3:5])

    shown = with_column_names(table(*ROWS[5:]), [before])

    assert shown and shown.startswith("ModelF: Accuracy = 25.10")


def test_group_names_and_rows_with_an_empty_cell_stay_inside_the_table() -> None:
    before = table("Intro.", HEADER, "Supervised", *ROWS[:2], "ModelX 21.00 0.80", "Zero-shot")

    assert with_column_names(table(*ROWS[3:]), [before]) == table(*NAMED[3:])


def test_a_row_with_an_empty_cell_is_not_named() -> None:
    # Its two numbers could be under any two of the names.
    before = table("Intro.", HEADER, *ROWS[:3])
    short = "ModelY 22.00 0.81"

    assert with_column_names(table(short, *ROWS[3:]), [before]) == table(short, *NAMED[3:])


def test_lines_that_end_a_table_are_not_crossed() -> None:
    apart = table("Intro.", HEADER, "", "Another part.", "", *ROWS[:3])

    assert with_column_names(table(*ROWS[3:]), [apart]) is None


def test_two_lines_of_numbers_are_no_table() -> None:
    assert with_column_names(ROWS[1], [table("Intro.", HEADER, ROWS[0])]) is None
    assert with_column_names(ROWS[2], [table("Intro.", HEADER, *ROWS[:2])]) == NAMED[2]


def test_a_rebuilt_header_gives_names_of_several_words() -> None:
    rebuilt = "Columns: Method | PSNR on indoor scenes | SSIM | LPIPS"

    shown = with_column_names(table(*ROWS[3:]), [table("Intro.", rebuilt, *ROWS[:3])])
    assert shown and shown.startswith("ModelD: PSNR on indoor scenes = 23.10, SSIM = 0.83")
    # Two columns are enough here; its first line may be cut, so the passage before is needed.
    two = table("BLEU 21.10 0.81", "ROUGE 22.10 0.82", "CIDEr 23.10 0.83")
    assert with_column_names(two, [table("Intro.", "Columns: Metric | Ours | Base")]) == table(
        "BLEU: Ours = 21.10, Base = 0.81",
        "ROUGE: Ours = 22.10, Base = 0.82",
        "CIDEr: Ours = 23.10, Base = 0.83",
    )


@pytest.mark.parametrize(
    "header",
    [
        "Table 3: PSNR LPIPS",  # a caption
        "Models scored for quality",  # a sentence: no column is called "for"
        "Method PSNR SSIM",  # one name short
        "Method PSNR SSIM LPIPS Time",  # one too many
        "Method PSNR SSIM PSNR",  # which PSNR?
        "Method Dataset PSNR SSIM",  # "Dataset" is over words, so the names are out of step
        "Method Change PSNR SSIM",  # half of "Rate Change", as are the next one's words
        "Method Length PSNR SSIM",
        "Approach (No Evidence Highlighting)",  # one name in three pieces
        "Method 88.4@ 82.1@ 82.2@",  # no names
        "10 20 30 40",  # the labels of an axis
        "Parameters 7.5M 8M 11.5M",  # a row
        "Task: PSNR SSIM LPIPS",  # a line about the rows under it
        "Method ↑ PSNR ↑ SSIM ↓ LPIPS",  # arrows before the names: "PSNR ↑" would be SSIM's
        "Dataset Images per class",  # a phrase
        "Method Success Rate Time",  # one name in two pieces, and one missing
        "Isomap LLE t-SNE MDS",  # nothing over the row names: the first is a number's
        "→ Skate Float Contact",  # the second line of a header
        "Models improve translation quality.",  # a sentence that starts like a header
        "Methods, tasks, metrics, scores",  # a list in a sentence
        "Method Encoder PSNR SSIM",  # "Encoder" is over words
    ],
)
def test_a_line_without_one_clear_name_per_column_names_nothing(header) -> None:
    before = table("Prose that ends the section.", header, *ROWS[:3])

    assert with_column_names(table(*ROWS[3:]), [before]) is None


@pytest.mark.parametrize("line", ["Indoor Outdoor Night", "PSNR ↑ SSIM (%) LPIPS"])
def test_a_second_header_line_makes_the_first_unclear(line) -> None:
    # Above the rows it is the lower half of a header in two lines; between rows, a new table's.
    above = table("Method Ours Base Prior", line, *ROWS[:4])
    assert with_column_names(above, []) is None

    between = table(HEADER, *ROWS[:3], line, *ROWS[3:])
    assert with_column_names(between, []) == table(HEADER, *NAMED[:3], line, *ROWS[3:])


def test_lines_that_end_in_one_number_are_no_table() -> None:
    lines = table("Task Overview", "Section 1", "Section 2", "Section 3")

    shown = with_column_names(table(HEADER, *ROWS[:3], "", lines), [])

    assert shown == table(HEADER, *NAMED[:3], "", lines)


def test_a_new_header_ends_the_table_above_it() -> None:
    # The second table has too few rows to get names; it must not get the first one's.
    second = table("Model Accuracy Recall Precision", *ROWS[3:5])

    shown = with_column_names(table(HEADER, *ROWS[:3], second), [])

    assert shown == table(HEADER, *NAMED[:3], second)


def test_a_wide_table_does_not_cost_the_first_one_its_names() -> None:
    names = " | ".join(f"{'a long column name ' * 20}{i}" for i in range(3))
    wide = table("Table 2: Speed.", f"Columns: Method | {names}", *ROWS[3:])

    shown = with_column_names(table(HEADER, *ROWS[:3], wide), [])

    assert shown == table(HEADER, *NAMED[:3], wide)


def test_two_columns_need_a_label_over_the_row_names() -> None:
    # Three words fit two columns by chance: here a group's name.
    rows = [f"Prompt{name} 2{i} 4{i}" for i, name in enumerate("ABCDE")]

    before = table("Intro.", "Stable Diffusion v1.4", *rows[:2])
    assert with_column_names(table(*rows[2:]), [before]) is None
    shown = with_column_names(table(*rows[2:]), [table("Intro.", "Method BLEU chrF", *rows[:2])])
    assert shown and shown.startswith("PromptC: BLEU = 22, chrF = 42")


def test_rows_with_a_number_left_over_in_their_name_are_not_named() -> None:
    # Five numbers, three names: the table has columns the header line does not show.
    rows = [f"Model{name} 40.8 M {i}.1 0.2 0.3" for i, name in enumerate("ABCDEF")]

    assert with_column_names(table(*rows[3:]), [table("Intro.", HEADER, *rows[:3])]) is None


def test_a_bibliography_is_no_table() -> None:
    entries = [f"Computer Vision, pages 42{i}-43{i}, 202{i}. 1 2 3" for i in range(6)]

    before = table("Intro.", "Vision Pattern Recognition Letters", *entries[:3])
    assert with_column_names(table(*entries[3:]), [before]) is None


@pytest.mark.parametrize("text", ["", "Plain prose with 3 robots and 12 objects."])
def test_text_without_rows_reads_no_other_passage(text) -> None:
    def before():
        raise AssertionError("read a passage it does not need")
        yield

    assert with_column_names(text, before()) is None


def test_only_the_passages_needed_are_read() -> None:
    read = []

    def before():
        for text in (table("Intro.", HEADER, *ROWS[:3]), "never needed"):
            read.append(text)
            yield text

    assert with_column_names(table(*ROWS[3:]), before()) and len(read) == 1


def test_the_first_passage_of_a_paper_and_very_long_ones() -> None:
    assert with_column_names(table(*ROWS), []) is None
    names = " | ".join(f"{'a long column name ' * 20}{i}" for i in range(3))
    long = with_column_names(table(*ROWS[3:]), [table("Intro.", f"Columns: Method | {names}")])
    assert len(names) * 5 > MAX_SHOWN and long is None  # it would crowd out the other passages
    started = time.perf_counter()
    with_column_names(table(*ROWS * 2000), [table(*ROWS * 2000)] * MAX_BACK)
    assert time.perf_counter() - started < 10
