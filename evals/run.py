import asyncio
import json
import os
from pathlib import Path

import requests

from scripts.mcp_server import mcp

CASES = Path(__file__).parent / "cases.json"


def get_tools() -> list[dict]:
    """The real tool definitions, so the eval sees the same descriptions as a client"""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
            },
        }
        for tool in asyncio.run(mcp.list_tools())
    ]


def first_call_arguments(case: dict, tools: list[dict]) -> dict | None:
    """Asks the model one question, returns None if it didn't call a tool"""
    response = requests.post(
        f"{os.environ['EVAL_BASE_URL']}/chat/completions",
        headers={"Authorization": f"Bearer {os.environ.get('EVAL_API_KEY', '')}"},
        json={
            "model": os.environ["EVAL_MODEL"],
            "messages": [
                {"role": "system", "content": f"Current local time: {case['now']}."},
                {"role": "user", "content": case["question"]},
            ],
            "tools": tools,
            "temperature": 0,
        },
        timeout=300,
    )
    response.raise_for_status()
    calls = response.json()["choices"][0]["message"].get("tool_calls")
    if not calls:
        return None
    return json.loads(calls[0]["function"]["arguments"])


def find_mistakes(expected: dict, actual: dict | None) -> list[str]:
    """Compares only the arguments listed in `expected`"""
    if actual is None:
        return ["no tool call"]
    return [
        f"{name}: expected {value!r}, got {actual.get(name)!r}"
        for name, value in expected.items()
        if actual.get(name) != value
    ]


def main():
    cases = json.loads(CASES.read_text())
    tools = get_tools()
    passed = 0
    for case in cases:
        mistakes = find_mistakes(case["expected"], first_call_arguments(case, tools))
        passed += not mistakes
        print(f"{'FAIL' if mistakes else 'PASS'} {case['id']}")
        for mistake in mistakes:
            print(f"     {mistake}")
    print(f"{passed}/{len(cases)} passed")
    return passed


if __name__ == "__main__":
    main()
