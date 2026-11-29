"""Optional transport for an OpenAI-compatible Chat Completions endpoint."""

import os

from openai import OpenAI


# The smolagents roles use the model name and endpoint configured for this run.
class Transport:
    def __init__(self):
        self.name = os.environ["SMOL_MODEL"]
        self.client = OpenAI(
            api_key=os.environ["SMOL_API_KEY"], base_url=os.environ["SMOL_BASE_URL"], max_retries=0
        )

    def request_tools(self, messages, tools, *, max_tokens, timeout):
        # Send the exact messages and tool definitions that the framework supplied.
        result = self.client.chat.completions.create(
            model=self.name,
            messages=messages,
            tools=tools,
            temperature=0.2,
            max_tokens=max_tokens,
            timeout=timeout,
        )
        # Return the raw reply, usage, and model name for the adapter's run log.
        return result.choices[0].message.model_dump(), result.usage.model_dump(), result.model
