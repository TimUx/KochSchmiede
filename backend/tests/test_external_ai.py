"""Error messages and model listing of the external AI providers."""
import anthropic
import httpx2
import pytest

from app.services import anthropic_parser
from app.services.external_ai_parser import _classify


class ProviderError(Exception):
    def __init__(self, message, status_code=429, body=None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


GEMINI_MESSAGE = (
    "429 RESOURCE_EXHAUSTED. You exceeded your current quota, please check your plan and billing details. "
)


@pytest.mark.parametrize(
    "exc",
    [
        ProviderError("Daily limit reached", body={"error": {"code": "quota_exceeded"}}),
        ProviderError(GEMINI_MESSAGE),
        ProviderError(GEMINI_MESSAGE + "'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier'"),
        ProviderError("You exceeded your current quota", body={"code": "insufficient_quota"}),
    ],
)
def test_used_up_quota_is_permanent(exc):
    reason, permanent = _classify(exc)
    assert "Kontingent" in reason
    assert permanent


@pytest.mark.parametrize(
    "exc",
    [
        ProviderError("Slow down", body={"error": {"code": "rate_limit_exceeded"}}),
        ProviderError("Slow down", body={"error": {"code": "too_many_requests"}}),
        ProviderError(GEMINI_MESSAGE + "'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier'"),
        ProviderError(
            "Rate limit reached. Add a payment method at https://platform.openai.com/account/billing",
            body={"code": "rate_limit_exceeded"},
        ),
    ],
)
def test_rate_limit_is_temporary(exc):
    reason, permanent = _classify(exc)
    assert "Rate-Limit" in reason
    assert not permanent


def test_quota_wording_only_matters_for_429():
    assert "Kontingent" not in _classify(ProviderError("quota service failed", status_code=503))[0]


def _model(model_id, **supported):
    return {
        "type": "model",
        "id": model_id,
        "display_name": model_id.title(),
        "created_at": "2026-01-01T00:00:00Z",
        "lifecycle": "active",
        "capabilities": {name: {"supported": value} for name, value in supported.items()} or None,
    }


def test_list_models_reads_sdk_capability_objects(monkeypatch):
    """Run the real SDK against a canned response, so its object types are used."""
    page = {
        "data": [
            _model("claude-opus-9", image_input=True, structured_outputs=True),
            _model("claude-text-1", image_input=False, structured_outputs=True),
            _model("claude-unknown"),
        ],
        "has_more": False,
        "first_id": None,
        "last_id": None,
    }
    http_client = anthropic.DefaultHttpxClient(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=page))
    )
    real_client = anthropic.Anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: real_client(http_client=http_client, **kw))

    models = anthropic_parser.list_models("test-key")

    assert [(m["id"], m["vision"], m["structured"]) for m in models] == [
        ("claude-opus-9", True, True),
        ("claude-text-1", False, True),
        ("claude-unknown", False, False),
    ]
    assert anthropic_parser.pick_model(models) == "claude-opus-9"
