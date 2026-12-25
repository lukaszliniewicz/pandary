from pathlib import Path

from scripts import check_docs


def test_public_link_cannot_depend_on_private_local_file(tmp_path: Path, monkeypatch) -> None:
    public = tmp_path / "README.md"
    private = tmp_path / "docs" / "status.md"
    private.parent.mkdir()
    private.write_text("# Private status\n")
    public.write_text("[Status](docs/status.md)\n")
    monkeypatch.setattr(check_docs, "REPOSITORY_ROOT", tmp_path)
    monkeypatch.setattr(check_docs, "publishable_files", lambda: {public})
    assert "private/untracked" in check_docs.validate_links([public])[0]
    public.write_text("[Reports](docs)\n")
    assert "private/untracked" in check_docs.validate_links([public])[0]


def test_private_doc_forced_into_index_is_rejected(tmp_path: Path, monkeypatch) -> None:
    for name in ["README.md", "CONTRIBUTING.md", "apps/android/README.md", "docs/README.md"]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Public\n")
    private = tmp_path / "docs" / "private" / "review.md"
    private.parent.mkdir()
    private.write_text("# Review\n")
    monkeypatch.setattr(check_docs, "REPOSITORY_ROOT", tmp_path)
    errors = check_docs.validate_authority([private])
    assert "private maintainer document is tracked" in errors[0]


def test_public_local_links_still_pass(tmp_path: Path, monkeypatch) -> None:
    public = tmp_path / "README.md"
    contract = tmp_path / "contract.md"
    contract.write_text("# Stable contract\n")
    public.write_text("[Contract](contract.md#stable-contract)\n")
    monkeypatch.setattr(check_docs, "REPOSITORY_ROOT", tmp_path)
    monkeypatch.setattr(check_docs, "publishable_files", lambda: {public, contract})
    assert check_docs.validate_links([public]) == []
