from cli import rca_ingest


def test_cli_says_why_a_file_with_no_text_is_refused(tmp_path, capsys) -> None:
    from tests.pdf_fixtures import make_pdf

    path = tmp_path / "scan.pdf"
    path.write_bytes(make_pdf([None]))

    assert rca_ingest.main([str(path)]) == 1

    err = capsys.readouterr().err
    assert "No text found in scan.pdf" in err and "Traceback" not in err


def test_cli_says_why_a_file_that_is_not_a_readable_pdf_is_refused(tmp_path, capsys) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4\n%minimal\n")

    assert rca_ingest.main([str(path)]) == 1

    err = capsys.readouterr().err
    assert "broken.pdf could not be read as a PDF" in err and "Traceback" not in err


def test_cli_says_why_a_broken_note_or_run_is_refused(tmp_path, capsys) -> None:
    for name, data in (("run.json", b"{bad"), ("note.md", b"caf\xe9")):
        path = tmp_path / name
        path.write_bytes(data)
        assert rca_ingest.main([str(path)]) == 1
        err = capsys.readouterr().err
        assert name in err and "Traceback" not in err
