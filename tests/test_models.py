from types import SimpleNamespace

import pytest

from selective_revocation.models import LangChainBackend, ResponseError


class StubChat:
    def __init__(self, content, usage=None):
        self.content = content
        self.usage = usage or {"input_tokens": 20, "output_tokens": 10}
        self.options = {}

    def bind(self, **kwargs):
        self.options = kwargs
        return self

    def invoke(self, messages):
        return SimpleNamespace(
            content=self.content,
            usage_metadata=self.usage,
            response_metadata={"model_name": "exact-provider-model"},
        )

    def get_num_tokens_from_messages(self, messages):
        return 20


def backend(content):
    model = LangChainBackend.__new__(LangChainBackend)
    model.model = StubChat(content)
    model.name = "test-model"
    return model


def test_provider_contract_and_usage():
    model = backend('```json\n{"text":"fact", "source_ids": ["public"], "send":false}\n```')
    completion = model.complete([], max_tokens=50, timeout=2)
    assert completion.reply.text == "fact"
    assert not completion.reply.send
    assert completion.model_id == "exact-provider-model"
    assert completion.input_tokens == 20
    assert model.model.options == {"max_tokens": 50, "timeout": 2}
    assert model.count_input([{"role": "user", "content": "hello"}]) == 20


def test_invalid_model_json_retains_usage_and_fails_closed():
    with pytest.raises(ResponseError) as caught:
        backend("not-json").complete([], max_tokens=50)
    assert caught.value.usage["output_tokens"] == 10


def test_content_blocks_and_missing_usage():
    model = backend([{"type": "text", "text": '{"text":"fact"}'}])
    assert model.complete([], max_tokens=50).reply.text == "fact"
    model.model.usage = None
    with pytest.raises(ValueError, match="token usage"):
        model.complete([], max_tokens=50)
