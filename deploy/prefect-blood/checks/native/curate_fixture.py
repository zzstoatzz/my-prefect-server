from pathlib import Path

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel


def fixture_model():
    async def answer(messages, info):
        root = Path.cwd() / "curate"
        with (root / "calls").open("a") as f:
            print("request", file=f)
        if (root / "mode").read_text() == "down" or len(
            (root / "calls").read_text().splitlines()
        ) == 1:
            raise TimeoutError
        assert "private-title" in str(messages)
        section = {
            "title": "section",
            "summary": "summary",
            "items": [{"item_id": "github:fixture#1", "note": "note", "highlight": True}],
        }
        data = {
            "title": "fixture",
            "headline": "summary",
            "generated_at": "placeholder",
            "sections": [section] * 4,
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, data)])

    return FunctionModel(answer, model_name="claude-haiku-5-5")
