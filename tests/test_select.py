from ingest.manifest import ManifestRow
from ingest.select import GB, Selection, select


def row(name, gb, file_type="in-network", desc=""):
    size = None if gb is None else int(gb * GB)
    return ManifestRow("uhc", file_type, name, f"https://x/{name}", f"x/{name}", "2026-11-01",
                       size, desc, "s", 1, "2026-11-14")


ROWS = [
    row("b_UMR_Choice-Plus.json.gz", 15),
    row("a_UMR_CHOICE-PLUS-TRAVEL.json.gz", 9),
    row("c_UMR_Options-PPO.json.gz", 2),
    row("d_UMR_Choice-Plus_big.json.gz", 80),
    row("e_allowed.json.gz", 0.001, file_type="allowed-amounts"),
    row("f_unknown_size.json.gz", None, desc="Choice Plus"),
]


def names(rows):
    return [r.file_name for r in rows]


def test_default_keeps_only_in_network_sorted_by_name():
    out = select(ROWS, Selection())
    assert names(out) == sorted(n for n in names(ROWS) if not n.startswith("e_"))


def test_include_regex_is_case_insensitive_and_checks_description():
    out = select(ROWS, Selection(include=r"choice.?plus"))
    assert names(out) == ["a_UMR_CHOICE-PLUS-TRAVEL.json.gz", "b_UMR_Choice-Plus.json.gz",
                          "d_UMR_Choice-Plus_big.json.gz", "f_unknown_size.json.gz"]


def test_size_band_excludes_unknown_sizes():
    out = select(ROWS, Selection(include="choice", min_bytes=5 * GB, max_bytes=20 * GB))
    assert names(out) == ["a_UMR_CHOICE-PLUS-TRAVEL.json.gz", "b_UMR_Choice-Plus.json.gz"]


def test_total_budget_skips_files_that_do_not_fit():
    out = select(ROWS, Selection(max_total_bytes=20 * GB, order="size"))
    # size order: f(None=0), c 2, a 9, b 15 (would exceed 20 -> skipped), d 80 (skipped)
    assert names(out) == ["f_unknown_size.json.gz", "c_UMR_Options-PPO.json.gz",
                          "a_UMR_CHOICE-PLUS-TRAVEL.json.gz"]


def test_max_files_and_exclude():
    out = select(ROWS, Selection(include="UMR", exclude="big", max_files=2))
    assert names(out) == ["a_UMR_CHOICE-PLUS-TRAVEL.json.gz", "b_UMR_Choice-Plus.json.gz"]
