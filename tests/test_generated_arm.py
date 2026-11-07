from pathlib import Path

import pytest

from lmtrust.polish import run_polish


class TestBlindSpots:

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_contract_nonexistent_target_raises_filenotfound(self, tmp_path: Path):
        # Assumption: target path exists on the filesystem
        # Violation: non-existent target path must be rejected with FileNotFoundError
        missing_target = tmp_path / "nonexistent_target_file.py"
        with pytest.raises(FileNotFoundError, match="Target path not found"):
            run_polish(missing_target)

    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_contract_directory_without_matching_files_returns_empty_list(self, tmp_path: Path):
        # Assumption: directory contains valid source files with supported extensions
        # Violation: directory has no supported files; must safely return an empty results list
        empty_dir = tmp_path / "empty_workspace"
        empty_dir.mkdir()
        (empty_dir / "notes.txt").write_text("not a supported source file", encoding="utf-8")
        results = run_polish(empty_dir)
        assert results == []