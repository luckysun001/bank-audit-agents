"""MCP 工具桥：把外部 MCP Server 的工具接到本仓工具注册表。

两个仓库（codeagents 与 bank-audit-agents）各有一套工具内核。物理合并会强迫
领域 Agent 依赖通用框架、并让两套注册表语义互相妥协；更稳的做法是走 MCP
这个标准协议：codeagents 已经能把 19 个内置工具作为 MCP Server 暴露出来，
本模块让银行审计 Agent 把它们当作本地工具调用。

这里只定义**契约层**，不 import MCP SDK：

* :func:`register_mcp_tools` 接收工具描述和一个同步 ``call(name, arguments)``，
  由调用方决定背后是真 MCP Session 还是测试替身；
* :class:`MCPSyncBridge` 提供异步调用端到同步调用的线程桥接（本仓 ``ToolSpec.run``
  是同步的），使用方需要自己创建 MCP client 并把它的异步调用传进来。

不注册任何内置工具、不改变既有 :class:`ToolSpec` / :class:`ToolRegistry` 的 API。
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Mapping, Optional

from bank_audit_agents.tools.base import ToolRegistry, ToolSpec, get_default_registry

__all__ = [
    "MCPToolDescriptor",
    "MCPCall",
    "mcp_descriptor_from_any",
    "register_mcp_tools",
    "MCPSyncBridge",
]

#: MCP 调用签名：工具名 + 参数字典 -> 任意结果
MCPCall = Callable[[str, Dict[str, Any]], Any]

#: 默认前缀。与内置工具（extract_amounts 等）同名时会覆盖，必须加前缀隔离。
DEFAULT_MCP_PREFIX = "mcp__"


@dataclass(frozen=True)
class MCPToolDescriptor:
    """从 MCP ``tools/list`` 响应里取出的一行工具描述（不依赖 SDK）。"""

    name: str
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=dict)


def mcp_descriptor_from_any(item: Any) -> MCPToolDescriptor:
    """从 dataclass / dict / 带同名属性的对象构造工具描述。

    ``input_schema`` 是 MCP 的标准 JSON Schema（``type`` / ``properties`` /
    ``required``），原样保留到 :attr:`ToolSpec.parameters`，供提示词与文档使用。
    """
    if isinstance(item, MCPToolDescriptor):
        return item
    if isinstance(item, Mapping):
        values: Dict[str, Any] = dict(item)
    elif all(hasattr(item, key) for key in ("name", "description", "input_schema")):
        values = {
            "name": item.name,
            "description": item.description,
            "input_schema": item.input_schema,
        }
    else:
        raise TypeError(
            "MCP 工具描述必须是 dict 或含 name/description/input_schema 的对象，"
            f"收到 {type(item).__name__}"
        )

    name = values.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("MCP 工具描述缺少合法的 name")
    schema = values.get("input_schema") or {}
    if not isinstance(schema, Mapping):
        raise ValueError(f"工具 {name} 的 input_schema 必须是映射，收到 {type(schema).__name__}")
    description = values.get("description") or ""
    if not isinstance(description, str):
        raise ValueError(f"工具 {name} 的 description 必须是字符串")
    return MCPToolDescriptor(name=name, description=description, input_schema=dict(schema))


def _mcp_spec(
    descriptor: MCPToolDescriptor,
    call: MCPCall,
    *,
    prefix: str,
    category: str,
) -> ToolSpec:
    tool_name = f"{prefix}{descriptor.name}"

    def invoke(**kwargs: Any) -> Any:
        return call(descriptor.name, kwargs)

    invoke.__name__ = tool_name.replace("-", "_").replace("__", "_")
    invoke.__doc__ = descriptor.description or f"MCP 工具: {descriptor.name}"
    return ToolSpec(
        name=tool_name,
        description=descriptor.description or f"MCP 工具: {descriptor.name}",
        func=invoke,
        parameters=dict(descriptor.input_schema),
        category=category,
    )


def register_mcp_tools(
    descriptors: Iterable[Any],
    call: MCPCall,
    *,
    registry: Optional[ToolRegistry] = None,
    prefix: str = DEFAULT_MCP_PREFIX,
    category: str = "mcp",
    override: bool = False,
) -> List[str]:
    """把 MCP 工具描述注册成本仓 :class:`ToolSpec`，返回注册后的工具名。

    Args:
        descriptors: MCP ``tools/list`` 的结果（dict / dataclass / 对象）。
        call: 同步调用端，签名 ``(原始工具名, 参数) -> 结果``；异常由
            :meth:`ToolSpec.run` 统一包装成失败的 :class:`ToolResult`。
        registry: 目标注册表，默认全局注册表。
        prefix: 注册名前缀，默认 ``mcp__``，防止与内置工具重名。
        category: 工具分类，便于按场景筛选。
        override: 同名时是否覆盖；默认 False，重名直接报错。

    Raises:
        ValueError: 工具描述非法，或未加前缀导致与已有工具重名。
    """
    if not callable(call):
        raise TypeError("call 必须是可调用对象")
    target = registry if registry is not None else get_default_registry()
    registered: List[str] = []
    for raw in descriptors:
        descriptor = mcp_descriptor_from_any(raw)
        spec = _mcp_spec(descriptor, call, prefix=prefix, category=category)
        target.register(spec, override=override)
        registered.append(spec.name)
    return registered


class MCPSyncBridge:
    """把异步 MCP 调用端包装成同步可调用对象。

    本仓工具是同步的（``ToolSpec.run`` 直接调 ``func(**kwargs)``），MCP 客户端
    API 是异步的。这里在后台线程养一个独立事件循环，避免要求调用方必须是
    异步环境，也不阻塞其它线程。

    用法::

        with MCPSyncBridge(session.call_tool) as call:
            register_mcp_tools(specs, call)
            registry.call("mcp__server__tool", x=1)
    """

    def __init__(
        self,
        call_async: Callable[[str, Dict[str, Any]], Awaitable[Any]],
        *,
        call_timeout: float = 120.0,
    ):
        if not callable(call_async):
            raise TypeError("call_async 必须是可调用对象")
        self.call_async = call_async
        self.call_timeout = call_timeout
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def running(self) -> bool:
        return self._loop is not None and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """启动后台事件循环；重复调用无副作用。"""
        if self.running:
            return
        loop = asyncio.new_event_loop()
        ready = threading.Event()

        def _run() -> None:
            asyncio.set_event_loop(loop)
            ready.set()
            loop.run_forever()

        thread = threading.Thread(target=_run, daemon=True, name="bank-audit-mcp-bridge")
        thread.start()
        ready.wait(timeout=5)
        self._loop, self._thread = loop, thread

    def __call__(self, name: str, arguments: Dict[str, Any]) -> Any:
        """在后台事件循环上执行异步调用，同步等待结果。"""
        if not self.running or self._loop is None:
            raise RuntimeError("MCPSyncBridge 未启动，请先调用 start() 或使用 with 语句")
        result = self.call_async(name, arguments)
        if not inspect.isawaitable(result):
            return result
        future = asyncio.run_coroutine_threadsafe(result, self._loop)
        return future.result(timeout=self.call_timeout)

    def close(self) -> None:
        """停止事件循环并回收线程；重复调用无副作用。"""
        if not self.running or self._loop is None or self._thread is None:
            return
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
        self._loop.close()
        self._loop, self._thread = None, None

    def __enter__(self) -> "MCPSyncBridge":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
