import asyncio
import pytest
from pydantic import BaseModel
from app.integrations.ai import AIMessage, AITool, AnthropicProvider, GeminiProvider, OpenAIProvider, ProviderConfig, ProviderError, _conversation, _system_text, get_provider, parse_structured

class Decision(BaseModel):
    action: str

def test_structured_output_is_validated_at_boundary():
    assert parse_structured('{"action":"dispatch"}', Decision).action == "dispatch"
    with pytest.raises(ProviderError):
        parse_structured('{"unexpected":true}', Decision)

def test_provider_selection_is_configurable_without_network_call():
    assert get_provider(ProviderConfig(provider="mock")).name == "mock"
    assert get_provider(ProviderConfig(provider="openai")).name == "openai"
    with pytest.raises(ProviderError):
        import asyncio
        asyncio.run(get_provider(ProviderConfig(provider="openai")).complete([], response_schema=Decision))

def test_mock_provider_is_not_used_as_a_fake_structured_provider():
    with pytest.raises(ProviderError):
        parse_structured(asyncio.run(get_provider(ProviderConfig(provider="mock")).complete([AIMessage(role="user", content="triage")], response_schema=Decision)), Decision)

def test_provider_boundary_separates_system_instructions_from_conversation():
    messages = [AIMessage(role="system", content="Use the maintenance policy."), AIMessage(role="user", content="The boiler is broken.")]
    assert _system_text(messages) == "Use the maintenance policy."
    assert [message.role for message in _conversation(messages)] == ["user"]

class _FakeResponse:
    is_error = False
    def __init__(self, body): self.body = body
    def json(self): return self.body

class _FakeClient:
    response_body = {}
    last_json = None
    async def __aenter__(self): return self
    async def __aexit__(self, *args): return None
    async def post(self, url, **kwargs):
        self.last_json = kwargs["json"]
        return _FakeResponse(self.response_body)

def test_openai_tool_call_is_normalized(monkeypatch):
    _FakeClient.response_body = {"output":[{"type":"function_call","call_id":"call-1","name":"create_task","arguments":"{\"request_id\":\"r1\"}"}]}
    monkeypatch.setattr("app.integrations.ai.httpx.AsyncClient", lambda **kwargs: _FakeClient())
    result = asyncio.run(OpenAIProvider(ProviderConfig(provider="openai", openai_api_key="test")).complete_with_tools([AIMessage(role="user", content="dispatch")], tools=[AITool(name="create_task", description="Create a task", parameters={"type":"object"})]))
    assert result.tool_calls[0].name == "create_task" and result.tool_calls[0].arguments["request_id"] == "r1"

def test_provider_usage_metadata_is_normalized(monkeypatch):
    _FakeClient.response_body = {"output_text":"ok","usage":{"input_tokens":12,"output_tokens":4}}
    monkeypatch.setattr("app.integrations.ai.httpx.AsyncClient", lambda **kwargs: _FakeClient())
    provider = OpenAIProvider(ProviderConfig(provider="openai", openai_api_key="test"))
    assert asyncio.run(provider.complete([AIMessage(role="user", content="hello")])) == "ok"
    assert provider.last_usage == {"input_tokens":12,"output_tokens":4}

def test_provider_transport_failure_is_normalized(monkeypatch):
    class BrokenClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
        async def post(self, *args, **kwargs): raise __import__("httpx").ConnectError("offline")
    monkeypatch.setattr("app.integrations.ai.httpx.AsyncClient", lambda **kwargs: BrokenClient())
    provider = OpenAIProvider(ProviderConfig(provider="openai", openai_api_key="test"))
    with pytest.raises(ProviderError, match="transport"):
        asyncio.run(provider.complete([AIMessage(role="user", content="hello")]))

def test_anthropic_tool_use_is_normalized(monkeypatch):
    _FakeClient.response_body = {"content":[{"type":"tool_use","id":"tool-1","name":"create_task","input":{"request_id":"r1"}}]}
    monkeypatch.setattr("app.integrations.ai.httpx.AsyncClient", lambda **kwargs: _FakeClient())
    result = asyncio.run(AnthropicProvider(ProviderConfig(provider="anthropic", anthropic_api_key="test")).complete_with_tools([AIMessage(role="system", content="Be safe."), AIMessage(role="user", content="dispatch")], tools=[AITool(name="create_task", description="Create a task", parameters={"type":"object"})]))
    assert result.tool_calls[0].id == "tool-1"

def test_gemini_function_call_is_normalized(monkeypatch):
    _FakeClient.response_body = {"candidates":[{"content":{"parts":[{"functionCall":{"name":"create_task","args":{"request_id":"r1"}}}]}}]}
    monkeypatch.setattr("app.integrations.ai.httpx.AsyncClient", lambda **kwargs: _FakeClient())
    result = asyncio.run(GeminiProvider(ProviderConfig(provider="gemini", google_api_key="test")).complete_with_tools([AIMessage(role="user", content="dispatch")], tools=[AITool(name="create_task", description="Create a task", parameters={"type":"object"})]))
    assert result.tool_calls[0].arguments["request_id"] == "r1"
