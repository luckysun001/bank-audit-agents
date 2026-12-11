"""
工具层

- :mod:`base`           工具抽象与注册表
- :mod:`rules`          审计规则引擎（内置常用监管指标规则）
- :mod:`document_tools` 文档结构化抽取（金额 / 比率 / 日期 / 主体 / 条款）
- :mod:`document_loader` 文档加载与 OCR（PDF/Word/Excel/图片 -> 纯文本）
- :mod:`mcp_bridge`     外部 MCP Server 工具接入（与 codeagents 工具内核互通）
"""

from bank_audit_agents.tools.base import (
    ToolRegistry,
    ToolResult,
    ToolSpec,
    get_default_registry,
    reset_default_registry,
    tool,
)
from bank_audit_agents.tools.document_loader import (
    SUPPORTED_EXTENSIONS,
    ExtractedDocument,
    MissingDependencyError,
    extract_document_text,
    load_document_text,
    ocr_image,
    ocr_pdf,
    supported_formats,
)
from bank_audit_agents.tools.document_tools import (
    extract_amounts,
    extract_dates,
    extract_parties,
    extract_percentages,
    split_sections,
    summarize_document,
)
from bank_audit_agents.tools.mcp_bridge import (
    MCPSyncBridge,
    MCPToolDescriptor,
    mcp_descriptor_from_any,
    register_mcp_tools,
)
from bank_audit_agents.tools.rules import (
    DEFAULT_RULES,
    AuditRule,
    RuleCategory,
    RuleEngine,
    RuleFinding,
    RuleSeverity,
    build_default_engine,
)

__all__ = [
    # 工具抽象
    "ToolResult",
    "ToolRegistry",
    "ToolSpec",
    "get_default_registry",
    "reset_default_registry",
    "tool",
    # MCP 工具桥
    "MCPSyncBridge",
    "MCPToolDescriptor",
    "mcp_descriptor_from_any",
    "register_mcp_tools",
    # 规则引擎
    "AuditRule",
    "RuleCategory",
    "RuleEngine",
    "RuleFinding",
    "RuleSeverity",
    "DEFAULT_RULES",
    "build_default_engine",
    # 文档工具
    "extract_amounts",
    "extract_percentages",
    "extract_dates",
    "extract_parties",
    "split_sections",
    "summarize_document",
    # 文档加载与 OCR
    "ExtractedDocument",
    "MissingDependencyError",
    "SUPPORTED_EXTENSIONS",
    "extract_document_text",
    "load_document_text",
    "ocr_image",
    "ocr_pdf",
    "supported_formats",
]
