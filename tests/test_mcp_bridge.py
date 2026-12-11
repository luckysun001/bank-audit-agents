"""MCP 工具桥测试：不依赖 MCP SDK，也不启动真实 stdio 子进程。"""

import asyncio
from concurrent.futures import TimeoutError as FutureTimeoutError

import pytest

from bank_audit_agents.tools.base import ToolRegistry
from bank_audit_agents.tools.mcp_bridge import (
    MCPSyncBridge,
    MCPToolDescriptor,
    mcp_descriptor_from_any,
    register_mcp_tools,
)

SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string", "description": "文件路径"}},
    "required": ["path"],
}


class TestDescriptors:
    def test_from_dict(self):
        spec = mcp_descriptor_from_any(
            {"name": "read_file", "description": "读文件", "input_schema": SCHEMA}
        )
        assert spec.name == "read_file"
        assert spec.input_schema == SCHEMA

    def test_from_dataclass_and_object(self):
        class Raw:
            name = "list_dir"

            description = "列目录"

            input_schema = {"type": "object"}

        assert mcp_descriptor_from_any(MCPToolDescriptor("a")).name == "a"
        assert mcp_descriptor_from_any(Raw()).name == "list_dir"

    def test_missing_description_and_schema_use_defaults(self):
        spec = mcp_descriptor_from_any({"name": "ping"})
        assert spec.description == ""
        assert spec.input_schema == {}

    def test_invalid_name(self):
        with pytest.raises(ValueError, match="name"):
            mcp_descriptor_from_any({"name": "  "})

    def test_invalid_schema(self):
        with pytest.raises(ValueError, match="input_schema"):
            mcp_descriptor_from_any({"name": "x", "input_schema": [1, 2]})

    def test_invalid_type(self):
        with pytest.raises(TypeError, match="MCP 工具描述"):
            mcp_descriptor_from_any(42)


class TestRegistration:
    def test_registers_with_prefix_and_keeps_schema(self):
        registry = ToolRegistry()
        names = register_mcp_tools(
            [{"name": "read_file", "description": "读文件", "input_schema": SCHEMA}],
            call=lambda name, args: "ok",
            registry=registry,
        )
        assert names == ["mcp__read_file"]
        spec = registry.get("mcp__read_file")
        assert spec is not None
        assert spec.category == "mcp"
        assert spec.parameters == SCHEMA
        assert "读文件" in spec.description

    def test_call_receives_original_name_and_kwargs(self):
        seen = {}

        def call(name, arguments):
            seen.update(name=name, arguments=arguments)
            return {"content": "done"}

        registry = ToolRegistry()
        register_mcp_tools([{"name": "run_pytest"}], call=call, registry=registry)
        result = registry.call("mcp__run_pytest", path="tests", q=True)
        assert result.success is True
        assert result.output == {"content": "done"}
        assert seen == {"name": "run_pytest", "arguments": {"path": "tests", "q": True}}

    def test_call_failure_becomes_failed_tool_result(self):
        def call(name, arguments):
            raise RuntimeError("MCP 连接已断开")

        registry = ToolRegistry()
        register_mcp_tools([{"name": "boom"}], call=call, registry=registry)
        result = registry.call("mcp__boom")
        assert result.success is False
        assert "MCP 连接已断开" in (result.error or "")

    def test_duplicate_name_is_rejected_by_default(self):
        registry = ToolRegistry()
        register_mcp_tools([{"name": "ping"}], call=lambda *_: 1, registry=registry)
        with pytest.raises(ValueError, match="工具已注册"):
            register_mcp_tools([{"name": "ping"}], call=lambda *_: 2, registry=registry)

    def test_override_replaces_existing_spec(self):
        registry = ToolRegistry()
        register_mcp_tools([{"name": "ping"}], call=lambda *_: 1, registry=registry)
        register_mcp_tools([{"name": "ping"}], call=lambda *_: 2, registry=registry, override=True)
        assert registry.call("mcp__ping").output == 2

    def test_custom_prefix_and_category(self):
        registry = ToolRegistry()
        names = register_mcp_tools(
            [{"name": "read_file"}],
            call=lambda *_: 1,
            registry=registry,
            prefix="codeagents__",
            category="external",
        )
        assert names == ["codeagents__read_file"]
        assert registry.list_tools(category="external")[0].name == names[0]

    def test_rejects_non_callable(self):
        with pytest.raises(TypeError, match="call"):
            register_mcp_tools([], call=None, registry=ToolRegistry())

    def test_accepts_codeagents_style_schema(self):
        """codeagents 的 MCP schema 就是标准 JSON Schema，这里应原样透传。"""
        schema = {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的命令"},
                "cwd": {"type": "string", "description": "工作目录"},
            },
            "required": ["command"],
            "additionalProperties": False,
        }
        registry = ToolRegistry()
        register_mcp_tools(
            [MCPToolDescriptor("run_command", "执行命令", schema)],
            call=lambda *_: 0,
            registry=registry,
        )
        assert registry.get("mcp__run_command").parameters == schema


class TestSyncBridge:
    def test_async_call_runs_on_background_loop(self):
        async def call(name, arguments):
            await asyncio.sleep(0)
            return f"{name}:{arguments['x']}"

        with MCPSyncBridge(call) as bridge:
            assert bridge.running is True
            assert bridge("echo", {"x": 3}) == "echo:3"
        assert bridge.running is False

    def test_sync_callable_is_passed_through(self):
        bridge = MCPSyncBridge(lambda name, args: args["x"] + 1)
        bridge.start()
        try:
            assert bridge("add", {"x": 4}) == 5
        finally:
            bridge.close()

    def test_call_before_start_raises(self):
        bridge = MCPSyncBridge(lambda *_: 1)
        with pytest.raises(RuntimeError, match="未启动"):
            bridge("x", {})

    def test_start_and_close_are_idempotent(self):
        bridge = MCPSyncBridge(lambda *_: 1)
        bridge.start()
        loop = bridge._loop
        bridge.start()
        assert bridge._loop is loop
        bridge.close()
        bridge.close()
        assert bridge._loop is None

    def test_call_timeout(self):
        async def call(name, arguments):
            await asyncio.sleep(1.0)
            return "late"

        # concurrent.futures.TimeoutError 在 3.11+ 与 asyncio.TimeoutError 同为
        # builtins.TimeoutError 的别名，3.10 下仍是两个类，两种都要接受
        with MCPSyncBridge(call, call_timeout=0.05) as bridge:
            with pytest.raises((FutureTimeoutError, asyncio.TimeoutError)):
                bridge("slow", {})

    def test_rejects_non_callable(self):
        with pytest.raises(TypeError, match="call_async"):
            MCPSyncBridge(None)

    def test_registered_tool_uses_bridge(self):
        async def call(name, arguments):
            await asyncio.sleep(0)
            return arguments["text"].upper()

        registry = ToolRegistry()
        with MCPSyncBridge(call) as bridge:
            register_mcp_tools(
                [{"name": "shout", "description": "转大写"}],
                call=bridge,
                registry=registry,
            )
            result = registry.call("mcp__shout", text="audit")
        assert result.success is True
        assert result.output == "AUDIT"
