"""Provider-neutral AI gateway boundary.

The application services depend on this contract, never on vendor SDK objects.
Adapters can be enabled by configuration as credentials become available.
"""
from os import getenv
from typing import Any, Protocol
import json
import httpx
from pydantic import BaseModel, Field

class AIMessage(BaseModel):
    role: str
    content: str

class AITool(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)

class AIToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)

class AIToolResponse(BaseModel):
    text: str = ""
    tool_calls: list[AIToolCall] = Field(default_factory=list)

class ProviderError(RuntimeError): pass

class AIProvider(Protocol):
    name: str
    async def complete(self, messages: list[AIMessage], *, response_schema: type[BaseModel] | None = None) -> str: ...

class ToolCallingProvider(AIProvider, Protocol):
    async def complete_with_tools(self, messages: list[AIMessage], *, tools: list[AITool]) -> AIToolResponse: ...

class ProviderConfig(BaseModel):
    provider: str = "mock"
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    google_api_key: str | None = None
    openai_model: str = "gpt-4.1-mini"
    anthropic_model: str = "claude-3-5-haiku-latest"
    gemini_model: str = "gemini-2.5-flash"

def load_provider_config() -> ProviderConfig:
    return ProviderConfig(provider=getenv("AI_PROVIDER", "mock"), openai_api_key=getenv("OPENAI_API_KEY"), anthropic_api_key=getenv("ANTHROPIC_API_KEY"), google_api_key=getenv("GOOGLE_API_KEY"), openai_model=getenv("OPENAI_MODEL", "gpt-4.1-mini"), anthropic_model=getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest"), gemini_model=getenv("GEMINI_MODEL", "gemini-2.5-flash"))

class MockProvider:
    name = "mock"
    model = "mock"
    last_usage: dict[str, int] = {}
    async def complete(self, messages: list[AIMessage], *, response_schema: type[BaseModel] | None = None) -> str:
        return "Mock provider response; configure AI_PROVIDER and the corresponding secret for a live provider."

    async def complete_with_tools(self, messages: list[AIMessage], *, tools: list[AITool]) -> AIToolResponse:
        raise ProviderError("mock provider does not support tool calling")

def _schema(response_schema: type[BaseModel] | None) -> dict | None:
    return response_schema.model_json_schema() if response_schema else None

def _system_text(messages: list[AIMessage]) -> str:
    return "\n\n".join(message.content for message in messages if message.role == "system")

def _conversation(messages: list[AIMessage]) -> list[AIMessage]:
    return [message for message in messages if message.role != "system"]

async def _post_json(client: httpx.AsyncClient, url: str, *, headers: dict, json_body: dict) -> httpx.Response:
    try:
        return await client.post(url, headers=headers, json=json_body)
    except httpx.HTTPError as exc:
        raise ProviderError("AI provider transport failed") from exc

class OpenAIProvider:
    name = "openai"
    def __init__(self, config: ProviderConfig): self.config = config; self.model = config.openai_model; self.last_usage: dict[str, int] = {}
    async def complete(self, messages: list[AIMessage], *, response_schema: type[BaseModel] | None = None) -> str:
        if not self.config.openai_api_key: raise ProviderError("OPENAI_API_KEY is not configured")
        self.last_usage = {}
        body = {"model": self.config.openai_model, "input": [m.model_dump() for m in messages]}
        schema = _schema(response_schema)
        if schema: body["text"] = {"format": {"type":"json_schema", "name":response_schema.__name__, "strict":True, "schema":schema}}
        async with httpx.AsyncClient(timeout=60) as client:
            response = await _post_json(client, "https://api.openai.com/v1/responses", headers={"Authorization":f"Bearer {self.config.openai_api_key}"}, json_body=body)
        if response.is_error: raise ProviderError(f"OpenAI request failed: {response.status_code}")
        data = response.json()
        usage = data.get("usage", {})
        self.last_usage = {"input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0)}
        return data.get("output_text") or next((part.get("text", "") for item in data.get("output", []) for part in item.get("content", []) if part.get("type") == "output_text"), "")

    async def complete_with_tools(self, messages: list[AIMessage], *, tools: list[AITool]) -> AIToolResponse:
        if not self.config.openai_api_key: raise ProviderError("OPENAI_API_KEY is not configured")
        self.last_usage = {}
        body = {"model": self.config.openai_model, "input": [m.model_dump() for m in messages], "tools":[{"type":"function","name":tool.name,"description":tool.description,"parameters":tool.parameters} for tool in tools]}
        async with httpx.AsyncClient(timeout=60) as client:
            response = await _post_json(client, "https://api.openai.com/v1/responses", headers={"Authorization":f"Bearer {self.config.openai_api_key}"}, json_body=body)
        if response.is_error: raise ProviderError(f"OpenAI request failed: {response.status_code}")
        data = response.json(); text_parts: list[str] = []; calls: list[AIToolCall] = []
        for item in data.get("output", []):
            if item.get("type") == "function_call":
                try: arguments = json.loads(item.get("arguments", "{}"))
                except json.JSONDecodeError as exc: raise ProviderError("OpenAI returned invalid tool arguments") from exc
                calls.append(AIToolCall(id=item.get("call_id", item.get("id", "")), name=item.get("name", ""), arguments=arguments))
            for part in item.get("content", []):
                if part.get("type") == "output_text": text_parts.append(part.get("text", ""))
        return AIToolResponse(text="".join(text_parts), tool_calls=calls)

class AnthropicProvider:
    name = "anthropic"
    def __init__(self, config: ProviderConfig): self.config = config; self.model = config.anthropic_model; self.last_usage: dict[str, int] = {}
    async def complete(self, messages: list[AIMessage], *, response_schema: type[BaseModel] | None = None) -> str:
        if not self.config.anthropic_api_key: raise ProviderError("ANTHROPIC_API_KEY is not configured")
        self.last_usage = {}
        schema_prompt = "Return only valid JSON matching this schema:\n" + json.dumps(_schema(response_schema)) if response_schema else ""
        system_prompt = "\n\n".join(part for part in (_system_text(messages), schema_prompt) if part)
        conversation = _conversation(messages)
        body = {"model": self.config.anthropic_model, "max_tokens": 2048, "messages":[m.model_dump() for m in conversation]}
        if system_prompt: body["system"] = system_prompt
        async with httpx.AsyncClient(timeout=60) as client:
            response = await _post_json(client, "https://api.anthropic.com/v1/messages", headers={"x-api-key":self.config.anthropic_api_key,"anthropic-version":"2023-06-01","content-type":"application/json"}, json_body=body)
        if response.is_error: raise ProviderError(f"Anthropic request failed: {response.status_code}")
        data = response.json(); usage = data.get("usage", {})
        self.last_usage = {"input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0)}
        return next((part.get("text", "") for part in data.get("content", []) if part.get("type") == "text"), "")

    async def complete_with_tools(self, messages: list[AIMessage], *, tools: list[AITool]) -> AIToolResponse:
        if not self.config.anthropic_api_key: raise ProviderError("ANTHROPIC_API_KEY is not configured")
        self.last_usage = {}
        conversation = _conversation(messages)
        system_prompt = _system_text(messages)
        body = {"model": self.config.anthropic_model, "max_tokens": 2048, "messages":[m.model_dump() for m in conversation], "tools":[{"name":tool.name,"description":tool.description,"input_schema":tool.parameters} for tool in tools]}
        if system_prompt: body["system"] = system_prompt
        async with httpx.AsyncClient(timeout=60) as client:
            response = await _post_json(client, "https://api.anthropic.com/v1/messages", headers={"x-api-key":self.config.anthropic_api_key,"anthropic-version":"2023-06-01","content-type":"application/json"}, json_body=body)
        if response.is_error: raise ProviderError(f"Anthropic request failed: {response.status_code}")
        text_parts: list[str] = []; calls: list[AIToolCall] = []
        for block in response.json().get("content", []):
            if block.get("type") == "text": text_parts.append(block.get("text", ""))
            if block.get("type") == "tool_use": calls.append(AIToolCall(id=block.get("id", ""), name=block.get("name", ""), arguments=block.get("input", {})))
        return AIToolResponse(text="".join(text_parts), tool_calls=calls)

class GeminiProvider:
    name = "gemini"
    def __init__(self, config: ProviderConfig): self.config = config; self.model = config.gemini_model; self.last_usage: dict[str, int] = {}
    async def complete(self, messages: list[AIMessage], *, response_schema: type[BaseModel] | None = None) -> str:
        if not self.config.google_api_key: raise ProviderError("GOOGLE_API_KEY is not configured")
        self.last_usage = {}
        conversation = _conversation(messages)
        contents = [{"role":"user" if m.role == "user" else "model", "parts":[{"text":m.content}]} for m in conversation]
        generation = {"temperature":0.1}
        if response_schema: generation.update({"responseMimeType":"application/json", "responseSchema":_schema(response_schema)})
        body = {"contents":contents,"generationConfig":generation}
        system_prompt = _system_text(messages)
        if system_prompt: body["systemInstruction"] = {"parts":[{"text":system_prompt}]}
        async with httpx.AsyncClient(timeout=60) as client:
            response = await _post_json(client, f"https://generativelanguage.googleapis.com/v1beta/models/{self.config.gemini_model}:generateContent", headers={"x-goog-api-key":self.config.google_api_key}, json_body=body)
        if response.is_error: raise ProviderError(f"Gemini request failed: {response.status_code}")
        data = response.json(); usage = data.get("usageMetadata", {})
        self.last_usage = {"input_tokens": usage.get("promptTokenCount", 0), "output_tokens": usage.get("candidatesTokenCount", 0)}
        return data["candidates"][0]["content"]["parts"][0]["text"]

    async def complete_with_tools(self, messages: list[AIMessage], *, tools: list[AITool]) -> AIToolResponse:
        if not self.config.google_api_key: raise ProviderError("GOOGLE_API_KEY is not configured")
        self.last_usage = {}
        conversation = _conversation(messages)
        contents = [{"role":"user" if m.role == "user" else "model", "parts":[{"text":m.content}]} for m in conversation]
        body: dict[str, Any] = {"contents":contents,"tools":[{"function_declarations":[{"name":tool.name,"description":tool.description,"parameters":tool.parameters} for tool in tools]}]}
        system_prompt = _system_text(messages)
        if system_prompt: body["systemInstruction"] = {"parts":[{"text":system_prompt}]}
        async with httpx.AsyncClient(timeout=60) as client:
            response = await _post_json(client, f"https://generativelanguage.googleapis.com/v1beta/models/{self.config.gemini_model}:generateContent", headers={"x-goog-api-key":self.config.google_api_key}, json_body=body)
        if response.is_error: raise ProviderError(f"Gemini request failed: {response.status_code}")
        parts = response.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text_parts = [part.get("text", "") for part in parts if part.get("text")]
        calls = [AIToolCall(id=part["functionCall"].get("name", ""), name=part["functionCall"].get("name", ""), arguments=part["functionCall"].get("args", {})) for part in parts if part.get("functionCall")]
        return AIToolResponse(text="".join(text_parts), tool_calls=calls)

def parse_structured(raw: str, schema: type[BaseModel]) -> BaseModel:
    """Validate model output at the boundary so malformed provider data cannot enter the domain."""
    try:
        return schema.model_validate_json(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        raise ProviderError(f"provider returned invalid structured output for {schema.__name__}") from exc

def get_provider(config: ProviderConfig | None = None) -> AIProvider:
    config = config or load_provider_config()
    if config.provider not in {"mock", "openai", "anthropic", "gemini"}:
        raise ValueError(f"unsupported AI provider: {config.provider}")
    return {"mock": MockProvider, "openai": lambda: OpenAIProvider(config), "anthropic": lambda: AnthropicProvider(config), "gemini": lambda: GeminiProvider(config)}[config.provider]()
