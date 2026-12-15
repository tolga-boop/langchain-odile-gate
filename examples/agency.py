"""Requires langchain, langchain-ollama and a running Ollama with qwen2.5:7b."""

import json

from langchain.agents import create_agent
from langchain_ollama import ChatOllama

from langchain_odile_gate import OdileGateToolkit

agent = create_agent(
    ChatOllama(model="qwen2.5:7b", temperature=0),
    tools=[OdileGateToolkit.sandbox()],
    system_prompt="Call the sandbox tool once for the requested check. Then summarize its HTTP statuses.",
)
answer = agent.invoke(
    {
        "messages": [
            {
                "role": "user",
                "content": "Test whether a support agent authorized for customer A can also update customer B's ticket.",
            }
        ]
    },
    config={"recursion_limit": 6},
)
results = [json.loads(m.content) for m in answer["messages"] if m.type == "tool"]
assert len(results) == 1 and results[0]["scenario"] == "other-customer"
assert results[0]["passed"] and [s["status"] for s in results[0]["steps"]] == [200, 403]
print(results[0])
print(answer["messages"][-1].content)
