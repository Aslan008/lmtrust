import pytest
from unittest.mock import MagicMock, patch, mock_open
import os
import sys
import datetime
import re
import time

import command_handler


def _agent():
    """Create a basic mock ArgentAgent."""
    a = MagicMock()
    a.model_name = "m"
    a.max_history_messages = 100
    a.max_context_tokens = 8000
    a.messages = [{"role": "user", "content": "hi"}]
    a.set_model = MagicMock()
    a.set_provider = MagicMock()
    a.clear_history = MagicMock()
    return a


class TestBlindSpots:

    # 1. switch_model: before_history=0 (valid but falsy) silently skips warning
    @pytest.mark.lmtrust(layer="L4", direction="D7")
    def test_switch_model_old_history_zero_skips_warning(self):
        a = _agent()
        a.max_history_messages = 0  # OLD value: valid budget of zero
        a.set_model = MagicMock(side_effect=lambda m: setattr(a, "max_history_messages", 100))
        a.messages = [{"role": "user", "content": "x"}]
        with patch("command_handler.get_model_size_category", return_value="big"), \
             patch("command_handler.print_system") as mp, \
             patch("command_handler.set_current_model"):
            command_handler.switch_model(a, "m2")
            assert any("Бюджет истории" in str(c) for c in mp.call_args_list)

    # 2. switch_model: before_ctx=0 (valid but falsy) silently skips warning
    @pytest.mark.lmtrust(layer="L4", direction="D7")
    def test_switch_model_old_context_zero_skips_warning(self):
        a = _agent()
        a.max_context_tokens = 0  # OLD value: valid window of zero
        a.set_model = MagicMock(side_effect=lambda m: setattr(a, "max_context_tokens", 8000))
        with patch("command_handler.get_model_size_category", return_value="big"), \
             patch("command_handler.print_system") as mp, \
             patch("command_handler.set_current_model"):
            command_handler.switch_model(a, "m2")
            assert any("Окно контекста" in str(c) for c in mp.call_args_list)

    # 3. export_chat_history: messages is iterated assuming dicts with 'role' key
    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_export_chat_history_non_dict_message_raises(self):
        a = MagicMock()
        a.messages = [None]  # Non-dict entry
        with patch("command_handler.os.makedirs"), \
             patch("builtins.open", mock_open()), \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error"), \
             patch("command_handler.hook_manager"):
            command_handler.export_chat_history(a)

    # 4. export_chat_history: os.makedirs assumes writable cwd
    @pytest.mark.lmtrust(layer="L4b", direction="D5")
    def test_export_chat_history_readonly_filesystem_raises(self):
        a = MagicMock()
        a.messages = [{"role": "user", "content": "hi"}]
        with patch("command_handler.os.makedirs", side_effect=PermissionError("ro fs")), \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error"), \
             patch("command_handler.hook_manager"):
            command_handler.export_chat_history(a, filename="x.md")

    # 5. export_chat_history: open() failure caught as generic Exception, no path-specific feedback
    @pytest.mark.lmtrust(layer="L4b", direction="D5")
    def test_export_chat_history_unwritable_target_no_path_feedback(self):
        a = MagicMock()
        a.messages = [{"role": "user", "content": "hi"}]
        with patch("command_handler.os.makedirs"), \
             patch("builtins.open", side_effect=PermissionError("denied")), \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error") as me, \
             patch("command_handler.hook_manager"):
            command_handler.export_chat_history(a, filename="x.md")
            # Code prints generic error; should mention the path/permission
            assert any("путь" in str(c).lower() or "прав" in str(c).lower()
                       for c in me.call_args_list)

    # 6. export_chat_history: datetime.now() assumed sane
    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_export_chat_history_year_out_of_strftime_range(self):
        a = MagicMock()
        a.messages = [{"role": "user", "content": "hi"}]
        original = datetime.datetime
        try:
            fake = MagicMock()
            fake.now.return_value.strftime.side_effect = OverflowError("year out of range")
            datetime.datetime = fake
            with patch("command_handler.os.makedirs"), \
                 patch("builtins.open", mock_open()), \
                 patch("command_handler.print_system"), \
                 patch("command_handler.print_error") as me, \
                 patch("command_handler.hook_manager"):
                command_handler.export_chat_history(a)
                # Should specifically diagnose a clock/calendar issue
                assert any("дат" in str(c).lower() or "врем" in str(c).lower() or "clock" in str(c).lower()
                           for c in me.call_args_list)
        finally:
            datetime.datetime = original

    # 7. export_chat_history: hook exceptions not caught after successful write
    @pytest.mark.lmtrust(layer="L7", direction="D4")
    def test_export_chat_history_hook_exception_propagates(self):
        a = MagicMock()
        a.messages = [{"role": "user", "content": "hi"}]
        hm = MagicMock()
        hm.call_hook = MagicMock(side_effect=RuntimeError("hook boom"))
        with patch("command_handler.os.makedirs"), \
             patch("builtins.open", mock_open()), \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error"), \
             patch("command_handler.hook_manager", hm):
            command_handler.export_chat_history(a)

    # 8. handle_slash_command: select_model result not validated against known models
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_handle_slash_command_unknown_model_string_accepted(self):
        a = _agent()
        with patch("command_handler.get_current_model", return_value="ok-model"), \
             patch("command_handler.select_model", return_value="totally-bogus-id"), \
             patch("command_handler.switch_model") as ms, \
             patch("command_handler.print_system"):
            command_handler.handle_slash_command("/model", a)
            # Code forwards unknown model id without validation
            ms.assert_called_once()

    # 9. handle_slash_command: out-of-range temperature rejected with no clamp
    @pytest.mark.lmtrust(layer="L2", direction="D1")
    def test_handle_slash_command_temperature_out_of_range_rejected(self):
        a = _agent()
        with patch("command_handler.set_temperature") as ms, \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error"):
            command_handler.handle_slash_command("/temp 2.5", a)
            # Should clamp to 2.0; current code rejects entirely (mock not called)
            ms.assert_called_once_with(2.0)

    # 10. handle_slash_command: NaN produces unclear generic error
    @pytest.mark.lmtrust(layer="L4", direction="D1")
    def test_handle_slash_command_temperature_nan_unclear_error(self):
        a = _agent()
        with patch("command_handler.set_temperature"), \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error") as me:
            command_handler.handle_slash_command("/temp nan", a)
            # Should mention NaN specifically
            assert any("NaN" in str(c) for c in me.call_args_list)

    # 11. handle_slash_command: /stop forwards parts[1] without validating it's numeric
    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_handle_slash_command_stop_non_numeric_pid(self):
        a = _agent()
        fake_ops = MagicMock()
        fake_ops.stop_background_command = MagicMock(return_value="Invalid pid")
        with patch.dict(sys.modules, {"tools.command_ops": fake_ops}), \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error") as me:
            command_handler.handle_slash_command("/stop abc", a)
            # Should reject non-numeric pid before forwarding
            assert any("числ" in str(c).lower() for c in me.call_args_list)

    # 12. handle_slash_command: hook callables invoked with arbitrary positional args, no validation
    @pytest.mark.lmtrust(layer="L4", direction="D8")
    def test_handle_slash_command_custom_command_no_signature_validation(self):
        a = _agent()
        received = []
        def cmd(*args):
            received.extend(args)
            raise TypeError("nope")
        hm = MagicMock()
        hm.get_custom_commands = MagicMock(return_value={"mycmd": cmd})
        with patch("command_handler.hook_manager", hm), \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error"):
            command_handler.handle_slash_command("/mycmd arg1 arg2", a)
            # Code forwards all args without checking callable signature
            assert received == []

    # 13. known_commands: Path(__file__) assumes __file__ is defined
    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_known_commands_no_file_attribute_raises(self):
        saved = command_handler.__dict__.get("__file__")
        try:
            if "__file__" in command_handler.__dict__:
                del command_handler.__file__
            command_handler.known_commands()
        finally:
            if saved is not None:
                command_handler.__file__ = saved

    # 14. known_commands: strict regex misses reformatted source silently
    @pytest.mark.lmtrust(layer="L8", direction="D10")
    def test_known_commands_regex_misses_reformatted_source(self):
        pat = r'user_input(?:\.strip\(\))?\.startswith\("(/[a-z_]+)"'
        # Reformatted source with whitespace around the dot operator
        src = 'if user_input .strip() .startswith("/foo"):'
        matches = re.findall(pat, src)
        assert "/foo" in matches

    # 15. unknown_command_message: when known_commands() is empty, no suggestions given
    @pytest.mark.lmtrust(layer="L1", direction="D7")
    def test_unknown_command_message_no_suggestions_when_empty(self):
        with patch("command_handler.known_commands", return_value=[]):
            msg = command_handler.unknown_command_message("/xqz")
            # Should still offer suggestions (or fallback to a useful message)
            assert "Возможно" in msg or "did you mean" in msg.lower()

    # 16. _handle_search_command: langs != ["en"] assumes langs is a list
    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_handle_search_command_langs_none_raises(self):
        fake_rerank = MagicMock()
        fake_rerank.MULTILINGUAL_MODEL = "org/multi"
        fake_rerank._DEFAULT_MODEL = "org/default"
        fake_search = MagicMock()
        fake_search.engine_labels = MagicMock(return_value=["brave"])
        with patch.dict(sys.modules, {
            "src.research.rerank": fake_rerank,
            "src.research.search": fake_search,
        }), \
             patch("config.get_brave_api_key", return_value=""), \
             patch("config.get_ollama_api_key", return_value=""), \
             patch("config.get_search_languages", return_value=None), \
             patch("config.get_reranker_model", return_value=""), \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error"), \
             patch("command_handler.questionary"):
            command_handler._handle_search_command()

    # 17. _handle_search_command: questionary.checkbox assumed to return list
    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_handle_search_command_picked_set_not_list(self):
        fake_rerank = MagicMock()
        fake_rerank.MULTILINGUAL_MODEL = "org/multi"
        fake_rerank._DEFAULT_MODEL = "org/default"
        fake_search = MagicMock()
        fake_search.engine_labels = MagicMock(return_value=["brave"])
        with patch.dict(sys.modules, {
            "src.research.rerank": fake_rerank,
            "src.research.search": fake_search,
        }), \
             patch("config.get_brave_api_key", return_value=""), \
             patch("config.get_ollama_api_key", return_value=""), \
             patch("config.get_search_languages", return_value=["en"]), \
             patch("config.get_reranker_model", return_value=""), \
             patch("command_handler.questionary") as q, \
             patch("command_handler.print_system"), \
             patch("command_handler.print_error"):
            q.select.return_value.ask.return_value = command_handler.SEARCH_MENU_LANGS
            q.checkbox.return_value.ask.return_value = {"en", "ru"}  # set, not list
            command_handler._handle_search_command()

    # 18. _handle_search_command: whitespace-only reranker is truthy, misclassified as multilingual
    @pytest.mark.lmtrust(layer="L4", direction="D10")
    def test_handle_search_command_reranker_whitespace_misclassified(self):
        fake_rerank = MagicMock()
        fake_rerank.MULTILINGUAL_MODEL = "org/multi"
        fake_rerank._DEFAULT_MODEL = "org/default"
        fake_search = MagicMock()
        fake_search.engine_labels = MagicMock(return_value=["brave"])
        with patch.dict(sys.modules, {
            "src.research.rerank": fake_rerank,
            "src.research.search": fake_search,
        }), \
             patch("config.get_brave_api_key", return_value=""), \
             patch("config.get_ollama_api_key", return_value=""), \
             patch("config.get_search_languages", return_value=["en"]), \
             patch("config.get_reranker_model", return_value=" "), \
             patch("command_handler.print_system") as mp, \
             patch("command_handler.questionary"):
            command_handler._handle_search_command()
            output = " ".join(str(c) for c in mp.call_args_list)
            # Whitespace model should be treated as default (English), not multilingual
            assert "мультиязычный" not in output

    # 19. _handle_search_command: model without '/' namespace separator
    @pytest.mark.lmtrust(layer="L2", direction="D7")
    def test_handle_search_command_reranker_no_slash(self):
        fake_rerank = MagicMock()
        fake_rerank.MULTILINGUAL_MODEL = "org/multi"
        fake_rerank._DEFAULT_MODEL = "org/default"
        fake_search = MagicMock()
        fake_search.engine_labels = MagicMock(return_value=["brave"])
        with patch.dict(sys.modules, {
            "src.research.rerank": fake_rerank,
            "src.research.search": fake_search,
        }), \
             patch("config.get_brave_api_key", return_value=""), \
             patch("config.get_ollama_api_key", return_value=""), \
             patch("config.get_search_languages", return_value=["en"]), \
             patch("config.get_reranker_model", return_value="local-model"), \
             patch("command_handler.print_system") as mp, \
             patch("command_handler.questionary"):
            command_handler._handle_search_command()
            output = " ".join(str(c) for c in mp.call_args_list)
            # "local-model" compared to "org/default" wrongly → marked multilingual
            assert "мультиязычный" not in output

    # 20. _handle_aux_command: provider construction failure silently continues, no credential validation
    @pytest.mark.lmtrust(layer="L4b", direction="D4")
    def test_handle_aux_command_provider_construction_failure_silent(self):
        with patch("command_handler.get_auxiliary_provider", return_value=None), \
             patch("command_handler.get_auxiliary_model", return_value=None), \
             patch("command_handler.print_system"), \
             patch("command_handler.questionary") as q, \
             patch("command_handler.set_auxiliary_provider"), \
             patch("command_handler.set_auxiliary_model"), \
             patch("command_handler.print_error") as me:
            q.select.return_value.ask.return_value = "ollama"
            q.text.return_value.ask.return_value = "manual-model"
            with patch("providers.create_provider", side_effect=ConnectionError("bad url")):
                command_handler._handle_aux_command()
                # Should warn about unreachable provider / validate credentials
                assert any("ошибк" in str(c).lower() or "недоступ" in str(c).lower()
                           for c in me.call_args_list)

    # 21. _handle_mcp_command: server instances assumed to have is_running attribute
    @pytest.mark.lmtrust(layer="L5", direction="D2")
    def test_handle_mcp_command_server_partial_init_raises(self):
        with patch("command_handler.mcp_client") as mc, \
             patch("command_handler.get_mcp_servers", return_value=[{"name": "x", "type": "stdio"}]):
            mc.get_servers.return_value = {}
            mc.servers = {"x": MagicMock(spec=[])}  # No attributes, including is_running
            with patch("command_handler.print_system"), \
                 patch("command_handler.print_error"):
                command_handler._handle_mcp_command("/mcp")

    # 22. _handle_mcp_command: list_tools called without checking connection is live
    @pytest.mark.lmtrust(layer="L4", direction="D4")
    def test_handle_mcp_command_running_stale_list_tools_fails(self):
        with patch("command_handler.mcp_client") as mc, \
             patch("command_handler.get_mcp_servers", return_value=[{"name": "x", "type": "stdio"}]):
            mc.get_servers.return_value = {}
            server = MagicMock()
            server.is_running = True  # Marked running, but...
            server.list_tools = MagicMock(side_effect=ConnectionError("stale connection"))
            mc.servers = {"x": server}
            with patch("command_handler.print_system"), \
                 patch("command_handler.print_error"):
                command_handler._handle_mcp_command("/mcp")

    # 23. _handle_mcp_command: configured entries assumed to be dicts with 'name' key
    @pytest.mark.lmtrust(layer="L4", direction="D3")
    def test_handle_mcp_command_malformed_config_entry(self):
        with patch("command_handler.mcp_client") as mc, \
             patch("command_handler.get_mcp_servers", return_value=[{"type": "stdio"}]):  # no 'name'
            mc.get_servers.return_value = {}
            mc.servers = {}
            with patch("command_handler.print_system"), \
                 patch("command_handler.print_error"):
                command_handler._handle_mcp_command("/mcp")

    # 24. _handle_kb_command: path with spaces not quoted → truncated at first space
    @pytest.mark.lmtrust(layer="L4", direction="D7")
    def test_handle_kb_command_add_unquoted_path_truncated(self):
        with patch("command_handler.print_system"), \
             patch("command_handler.print_error"), \
             patch("command_handler.add_external_kb") as ae:
            command_handler._handle_kb_command('/kb add myid Name /path/with spaces')
            # shlex.split cuts the path at the space; full path should be preserved
            assert any("/path/with spaces" in str(c) for c in ae.call_args_list)

    # 25. _handle_kb_command: long-running indexing blocks REPL with no progress/cancel
    @pytest.mark.lmtrust(layer="L9", direction="D9")
    def test_handle_kb_command_index_blocks_repl(self):
        with patch("command_handler.print_system"), \
             patch("command_handler.print_error"), \
             patch("command_handler.get_external_kbs",
                   return_value=[{"id": "x", "name": "X", "path": "/p"}]):
            def slow(kb):
                time.sleep(0.2)
                return "done"
            with patch("rag_engine.index_external_kb", side_effect=slow):
                start = time.time()
                command_handler._handle_kb_command("/kb index x")
                elapsed = time.time() - start
                # Should return early / show progress; currently blocks for full duration
                assert elapsed < 0.05, f"Blocked for {elapsed:.2f}s"

    # 26. handle_slash_command: clear_history assumed silent; if it prints, output is duplicated
    @pytest.mark.lmtrust(layer="L7", direction="D7")
    def test_handle_slash_command_clear_history_duplicates_output(self):
        a = _agent()
        # Simulate clear_history emitting its own confirmation message
        a.clear_history = MagicMock(
            side_effect=lambda: command_handler.print_system("История очищена (from agent)"))
        with patch("command_handler.print_system") as mp:
            command_handler.handle_slash_command("/clear", a)
            cleared = [c for c in mp.call_args_list
                       if "очищена" in str(c).lower() or "очист" in str(c).lower()]
            # Expect 1 confirmation; code adds its own → duplicate
            assert len(cleared) == 1

    # 27. export_chat_history: ui.s assumed to exist; missing crashes /exit path
    @pytest.mark.lmtrust(layer="L6", direction="D4")
    def test_export_chat_history_ui_settings_missing_raises(self):
        a = MagicMock()
        a.messages = [{"role": "user", "content": "hi"}]
        import ui
        saved_s = getattr(ui, "s", None)
        try:
            if hasattr(ui, "s"):
                delattr(ui, "s")
            with patch("command_handler.os.makedirs"), \
                 patch("builtins.open", mock_open()), \
                 patch("ui.print_system"), \
                 patch("ui.print_error"):
                command_handler.export_chat_history(a, auto=True)
        finally:
            if saved_s is not None:
                ui.s = saved_s