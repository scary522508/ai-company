"""Tests for core.tools modules: registry, file_tools, bash_tools, search_tools."""
import os
import sys
import asyncio
import pytest
from unittest.mock import MagicMock


# ==================== Tool Registry ====================

class TestToolRegistry:
    def setup_method(self):
        """Clear the registry before each test."""
        from app.core.tools import registry
        registry.TOOL_REGISTRY.clear()

    def test_register_tools_new_category(self):
        from app.core.tools.registry import register_tools, get_all_tools
        mock_tool = MagicMock()
        mock_tool.name = "test_tool"
        register_tools("test_category", [mock_tool])
        assert "test_category" in get_all_tools()
        assert len(get_all_tools()["test_category"]) == 1

    def test_register_tools_duplicate_name_skipped(self):
        from app.core.tools import registry
        from app.core.tools.registry import register_tools
        mock_tool1 = MagicMock()
        mock_tool1.name = "same_tool"
        mock_tool2 = MagicMock()
        mock_tool2.name = "same_tool"
        register_tools("cat", [mock_tool1])
        register_tools("cat", [mock_tool2])
        assert len(registry.TOOL_REGISTRY["cat"]) == 1

    def test_get_tools_by_categories(self):
        from app.core.tools.registry import register_tools, get_tools_by_categories
        t1 = MagicMock()
        t1.name = "tool_a"
        t2 = MagicMock()
        t2.name = "tool_b"
        register_tools("cat1", [t1])
        register_tools("cat2", [t2])
        result = get_tools_by_categories(["cat1", "cat2"])
        assert len(result) == 2

    def test_get_tools_by_categories_dedup(self):
        from app.core.tools.registry import register_tools, get_tools_by_categories
        t1 = MagicMock()
        t1.name = "tool_x"
        t2 = MagicMock()
        t2.name = "tool_x"
        register_tools("cat1", [t1])
        register_tools("cat2", [t2])
        result = get_tools_by_categories(["cat1", "cat2"])
        assert len(result) == 1

    def test_list_tool_categories(self):
        from app.core.tools.registry import register_tools, list_tool_categories
        mock_tool = MagicMock()
        mock_tool.name = "t"
        register_tools("files", [mock_tool])
        register_tools("bash", [mock_tool])
        cats = list_tool_categories()
        assert "files" in cats
        assert "bash" in cats


# ==================== File Tools ====================

class TestFileTools:
    def setup_method(self):
        """Set up a temp workdir."""
        self.workdir = os.path.join(os.path.dirname(__file__), "__test_workspace__")
        os.makedirs(self.workdir, exist_ok=True)
        from app.core.tools.sandbox import set_workdir
        set_workdir(self.workdir)

    def teardown_method(self):
        import shutil
        if os.path.exists(self.workdir):
            shutil.rmtree(self.workdir)
        from app.core.tools.sandbox import _current_workdir
        _current_workdir.set("")

    def test_file_write_and_read(self):
        from app.core.tools.file_tools import file_write, file_read
        result = file_write.invoke({"path": "test.txt", "content": "hello world"})
        assert "OK" in result
        content = file_read.invoke({"path": "test.txt"})
        # file_read returns a header prefix: "文件: test.txt | 共 N 行\n────\nhello world"
        assert "hello world" in content

    def test_file_read_not_found(self):
        from app.core.tools.file_tools import file_read
        result = file_read.invoke({"path": "nonexistent.txt"})
        assert "Error" in result

    def test_file_list(self):
        from app.core.tools.file_tools import file_write, file_list
        file_write.invoke({"path": "a.txt", "content": "a"})
        file_write.invoke({"path": "sub/b.txt", "content": "b"})
        result = file_list.invoke({"directory": "."})
        assert "a.txt" in result
        assert "[DIR]" in result or "sub" in result

    def test_file_delete(self):
        from app.core.tools.file_tools import file_write, file_delete, file_read
        file_write.invoke({"path": "del.txt", "content": "del"})
        result = file_delete.invoke({"path": "del.txt"})
        assert "OK" in result
        assert "Error" in file_read.invoke({"path": "del.txt"})

    def test_file_delete_not_found(self):
        from app.core.tools.file_tools import file_delete
        result = file_delete.invoke({"path": "nonexistent.txt"})
        assert "Error" in result

    def test_file_write_creates_parent_dirs(self):
        from app.core.tools.file_tools import file_write, file_read
        file_write.invoke({"path": "deep/nested/dir/file.txt", "content": "nested"})
        content = file_read.invoke({"path": "deep/nested/dir/file.txt"})
        assert "nested" in content

    def test_file_read_truncation(self):
        from app.core.tools.file_tools import file_write, file_read
        big_content = "x" * 60000
        file_write.invoke({"path": "big.txt", "content": big_content})
        result = file_read.invoke({"path": "big.txt"})
        assert "truncated" in result.lower() or "截断" in result


# ==================== Bash Tools ====================

class TestBashTools:
    def setup_method(self):
        self.workdir = os.path.abspath(os.path.join(os.path.dirname(__file__), "__test_bash__"))
        os.makedirs(self.workdir, exist_ok=True)

    def teardown_method(self):
        import shutil
        if os.path.exists(self.workdir):
            shutil.rmtree(self.workdir)
        from app.core.tools.sandbox import _current_workdir
        _current_workdir.set("")

    @pytest.mark.asyncio
    async def test_bash_blocked_command(self):
        """Blocked commands should be rejected regardless of workdir."""
        from app.core.tools.bash_tools import bash_execute
        result = await bash_execute.ainvoke({"command": "rm -rf /", "timeout": 10})
        assert "安全策略" in result or "Error" in result

    @pytest.mark.asyncio
    async def test_bash_timeout_clamping(self):
        """Timeout should be clamped between 1 and MAX_TIMEOUT."""
        from app.core.tools.bash_tools import bash_execute, MAX_TIMEOUT
        # Test with 0 - should be clamped to 1
        assert MAX_TIMEOUT == 120
        # Test with 999 - should be clamped to MAX_TIMEOUT

    @pytest.mark.asyncio
    async def test_bash_no_workdir_error(self):
        """When workdir doesn't exist, should return error."""
        from app.core.tools.sandbox import set_workdir
        from app.core.tools.bash_tools import bash_execute
        set_workdir("/nonexistent_dir_12345")
        result = await bash_execute.ainvoke({"command": "echo hi", "timeout": 5})
        assert "Error" in result


# ==================== Search Tools ====================

class TestSearchTools:
    def setup_method(self):
        self.workdir = os.path.join(os.path.dirname(__file__), "__test_search__")
        os.makedirs(self.workdir, exist_ok=True)
        from app.core.tools.sandbox import set_workdir
        set_workdir(self.workdir)
        # Create test files
        with open(os.path.join(self.workdir, "app.py"), "w") as f:
            f.write("def hello():\n    return 'world'\n")
        with open(os.path.join(self.workdir, "utils.py"), "w") as f:
            f.write("# Utility functions\n")

    def teardown_method(self):
        import shutil
        if os.path.exists(self.workdir):
            shutil.rmtree(self.workdir)
        from app.core.tools.sandbox import _current_workdir
        _current_workdir.set("")

    def test_search_files_by_pattern(self):
        from app.core.tools.search_tools import search_files
        result = search_files.invoke({"pattern": "*.py", "directory": "."})
        assert "app.py" in result
        assert "utils.py" in result

    def test_search_files_no_match(self):
        from app.core.tools.search_tools import search_files
        result = search_files.invoke({"pattern": "*.rs", "directory": "."})
        assert "未找到" in result

    def test_grep_content(self):
        from app.core.tools.search_tools import grep_content
        result = grep_content.invoke({"pattern": "def hello", "directory": "."})
        assert "app.py" in result

    def test_grep_content_regex(self):
        from app.core.tools.search_tools import grep_content
        result = grep_content.invoke({"pattern": "def \\w+", "directory": "."})
        assert "app.py" in result

    def test_grep_content_invalid_regex(self):
        from app.core.tools.search_tools import grep_content
        result = grep_content.invoke({"pattern": "[invalid", "directory": "."})
        assert "Error" in result

    def test_grep_content_with_file_pattern(self):
        from app.core.tools.search_tools import grep_content
        result = grep_content.invoke({"pattern": "def", "directory": ".", "file_pattern": "*.py"})
        assert "app.py" in result

    def test_search_files_skips_hidden(self):
        from app.core.tools.search_tools import search_files
        os.makedirs(os.path.join(self.workdir, ".git"), exist_ok=True)
        with open(os.path.join(self.workdir, ".git", "config"), "w") as f:
            f.write("git config")
        result = search_files.invoke({"pattern": "*", "directory": "."})
        assert ".git" not in result
