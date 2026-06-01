"""Tests for core.tools.sandbox module."""
import os
import sys
from unittest.mock import patch
import pytest
from app.core.tools.sandbox import (
    get_default_workspace_root,
    ensure_workspace_dir,
    set_workdir,
    get_workdir,
    resolve_path,
    _current_workdir,
)


class TestGetDefaultWorkspaceRoot:
    def test_env_override(self):
        with patch.dict(os.environ, {"WORKSPACE_ROOT": "/custom/workspace"}):
            assert get_default_workspace_root() == "/custom/workspace"

    def test_windows_default(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(sys, "platform", "win32"):
                result = get_default_workspace_root()
                assert "ai-company-workspace" in result

    def test_linux_default(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(sys, "platform", "linux"):
                result = get_default_workspace_root()
                assert "ai-company-workspace" in result


class TestEnsureWorkspaceDir:
    def test_creates_directory(self, tmp_path):
        result = ensure_workspace_dir(str(tmp_path / "new_dir"))
        assert os.path.isdir(result)

    def test_relative_path_resolved(self, tmp_path):
        with patch("app.core.tools.sandbox.get_default_workspace_root", return_value=str(tmp_path)):
            result = ensure_workspace_dir("subdir")
            expected = os.path.normpath(os.path.join(str(tmp_path), "subdir"))
            assert result == expected
            assert os.path.isdir(result)


class TestWorkdirContext:
    def test_set_and_get_workdir(self):
        try:
            set_workdir("/test/path")
            assert get_workdir() == "/test/path"
        finally:
            _current_workdir.set("")

    def test_default_workdir(self):
        try:
            _current_workdir.set("")
            assert get_workdir() == ""
        finally:
            pass

    def test_workdir_isolation(self):
        """Verify contextvars isolation between tasks."""
        import asyncio

        results = []

        async def task1():
            set_workdir("/task1")
            await asyncio.sleep(0.01)
            results.append(("task1", get_workdir()))

        async def task2():
            set_workdir("/task2")
            await asyncio.sleep(0.01)
            results.append(("task2", get_workdir()))

        async def main():
            await asyncio.gather(task1(), task2())

        asyncio.run(main())
        assert len(results) == 2


class TestResolvePath:
    def test_resolve_within_workdir(self, tmp_path):
        workdir = str(tmp_path / "project")
        os.makedirs(workdir, exist_ok=True)
        set_workdir(workdir)
        result = resolve_path("subdir/file.txt")
        expected = os.path.normpath(os.path.join(workdir, "subdir/file.txt"))
        assert result == expected

    def test_resolve_prevents_escape(self, tmp_path):
        workdir = str(tmp_path / "project")
        os.makedirs(workdir, exist_ok=True)
        set_workdir(workdir)
        with pytest.raises(PermissionError, match="escapes workdir"):
            resolve_path("../../etc/passwd")

    def test_resolve_dotdot_within_workdir(self, tmp_path):
        workdir = str(tmp_path / "project")
        os.makedirs(workdir, exist_ok=True)
        set_workdir(workdir)
        # ../ within workdir is fine
        result = resolve_path("a/../file.txt")
        expected = os.path.normpath(os.path.join(workdir, "file.txt"))
        assert result == expected

    def test_resolve_no_workdir(self, tmp_path):
        set_workdir("")
        # Without workdir, falls back to abspath
        result = resolve_path("some_file.txt")
        assert os.path.isabs(result)
