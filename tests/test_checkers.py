"""State-based checker tests: each checker passes and fails on real state."""

from evals.checkers import (
    DirectoryListingEqualsChecker,
    FileContentEqualsChecker,
    FileExistsChecker,
)


def test_file_exists_checker(tmp_path):
    checker = FileExistsChecker("a.txt")
    assert not checker.check(tmp_path).passed
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    result = checker.check(tmp_path)
    assert result.passed
    assert result.checker == "file_exists:a.txt"


def test_file_content_equals_checker(tmp_path):
    checker = FileContentEqualsChecker("a.txt", "hello\n")
    assert not checker.check(tmp_path).passed  # missing file fails
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    assert checker.check(tmp_path).passed
    (tmp_path / "a.txt").write_text("hell0\n", encoding="utf-8")
    result = checker.check(tmp_path)
    assert not result.passed
    assert "differs" in result.detail


def test_directory_listing_equals_checker(tmp_path):
    folder = tmp_path / "exports"
    folder.mkdir()
    checker = DirectoryListingEqualsChecker("exports", ("b.txt", "a.txt"))
    assert not checker.check(tmp_path).passed  # empty folder fails
    (folder / "a.txt").write_text("1", encoding="utf-8")
    (folder / "b.txt").write_text("2", encoding="utf-8")
    assert checker.check(tmp_path).passed  # order-insensitive
    (folder / "c.txt").write_text("3", encoding="utf-8")
    assert not checker.check(tmp_path).passed  # extra entry fails


def test_directory_listing_missing_directory_fails(tmp_path):
    checker = DirectoryListingEqualsChecker("nope", ())
    assert not checker.check(tmp_path).passed
