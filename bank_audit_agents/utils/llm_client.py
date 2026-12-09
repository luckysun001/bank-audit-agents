"""
LLM 客户端模块
统一封装 OpenAI / LangChain LLM 调用，支持 mock fallback
"""

import asyncio
import hashlib
import json
from typing import Any, Dict, Optional, cast

from bank_audit_agents.config.settings import get_settings
from bank_audit_agents.utils.logger import get_logger

logger = get_logger(__name__)


class LLMClient:
    """
    LLM 客户端
    - 当 openai_api_key 已配置时，使用真实 LLM 调用
    - 未配置时，回退到 mock 模式（调用方提供的 fallback 函数）
    """

    def __init__(self, settings=None):
        self.settings = settings or get_settings()
        self._client = None
        self._is_available = bool(self.settings.openai_api_key)
        self._response_cache: Dict[str, str] = {}

        if self._is_available:
            try:
                from openai import AsyncOpenAI

                self._client = AsyncOpenAI(
                    api_key=self.settings.openai_api_key,
                    base_url=self.settings.openai_base_url or None,
                )
                logger.info("LLM 客户端已初始化（真实 API 模式）")
            except ImportError:
                logger.warning("openai 包未安装，LLM 客户端回退到 mock 模式")
                self._is_available = False
            except Exception as e:
                logger.warning(f"LLM 客户端初始化失败: {e}，回退到 mock 模式")
                self._is_available = False
        else:
            logger.info("LLM 客户端运行在 mock 模式（未配置 openai_api_key）")

    @property
    def is_mock_mode(self) -> bool:
        return not self._is_available

    @staticmethod
    def _make_cache_key(
        system_prompt: str,
        user_prompt: str,
        temperature: float,
        max_tokens: int,
        response_format_json: bool,
    ) -> str:
        """根据请求参数生成缓存键。"""
        raw = f"{system_prompt}|{user_prompt}|{temperature}|{max_tokens}|{response_format_json}"
        return str(hashlib.md5(raw.encode("utf-8")).hexdigest())

    async def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        response_format_json: bool = False,
    ) -> str:
        """
        调用 LLM 对话接口

        Args:
            system_prompt: 系统提示词
            user_prompt: 用户输入
            temperature: 温度参数
            max_tokens: 最大 token 数
            response_format_json: 是否要求 JSON 格式输出

        Returns:
            LLM 返回的文本
        """
        if not self._is_available:
            raise RuntimeError("LLM 不可用（mock 模式），请提供 mock fallback")

        temp = temperature if temperature is not None else self.settings.llm_temperature
        tokens = max_tokens or self.settings.llm_max_tokens

        cache_key = self._make_cache_key(
            system_prompt, user_prompt, temp, tokens, response_format_json
        )
        if cache_key in self._response_cache:
            logger.debug("LLM 响应命中本地缓存")
            return self._response_cache[cache_key]

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        kwargs: Dict[str, Any] = {
            "model": self.settings.default_llm_model,
            "messages": messages,
            "temperature": temp,
            "max_tokens": tokens,
        }

        if response_format_json:
            kwargs["response_format"] = {"type": "json_object"}

        for attempt in range(self.settings.llm_max_retries):
            try:
                response = await self._client.chat.completions.create(**kwargs)
                content = str(response.choices[0].message.content or "")
                logger.debug(f"LLM 调用成功，返回 {len(content)} 字符")
                if len(self._response_cache) < 1024:
                    self._response_cache[cache_key] = content
                return content
            except Exception as e:
                logger.warning(f"LLM 调用失败（第 {attempt + 1} 次）: {e}")
                if attempt < self.settings.llm_max_retries - 1:
                    await asyncio.sleep(2**attempt)
                else:
                    raise
        raise RuntimeError("chat: unreachable")  # pragma: no cover

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        调用 LLM 并解析 JSON 响应

        Returns:
            解析后的 JSON 字典
        """
        content = await self.chat(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            response_format_json=True,
        )
        return cast(Dict[str, Any], json.loads(content))

    async def call_with_fallback(
        self,
        system_prompt: str,
        user_prompt: str,
        fallback_fn,
        temperature: Optional[float] = None,
        response_format_json: bool = False,
    ) -> Any:
        """
        调用 LLM，失败或 mock 模式时使用 fallback 函数

        Args:
            system_prompt: 系统提示词
            user_prompt: 用户输入
            fallback_fn: 回退函数（同步或异步），返回 mock 结果
            temperature: 温度参数
            response_format_json: 是否要求 JSON 格式

        Returns:
            LLM 结果或 fallback 结果
        """
        if self._is_available:
            try:
                if response_format_json:
                    return await self.chat_json(system_prompt, user_prompt, temperature)
                else:
                    return await self.chat(system_prompt, user_prompt, temperature)
            except Exception as e:
                logger.warning(f"LLM 调用失败，使用 fallback: {e}")

        # 执行 fallback
        result = fallback_fn()
        if asyncio.iscoroutine(result):
            result = await result
        return result


# 全局单例
_llm_client: Optional[LLMClient] = None


def get_llm_client() -> LLMClient:
    """获取全局 LLM 客户端实例"""
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient()
    return _llm_client


def set_llm_client(client: Optional[LLMClient]) -> None:
    """替换全局 LLM 客户端（测试注入与运行时切换用）。

    传 ``None`` 等价于 :func:`reset_llm_client`。

    注意：各 Agent 在 ``__init__`` 时就取走了客户端引用，
    因此**必须在创建 Agent 之前调用**才能对已有 Agent 生效。
    """
    global _llm_client
    _llm_client = client


def reset_llm_client() -> None:
    """清空全局客户端，下次 :func:`get_llm_client` 会按当前配置重建"""
    set_llm_client(None)
