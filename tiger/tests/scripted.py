"""A scripted model for the tests: a Pydantic AI FunctionModel that plays given turns, so that a session runs as it
does with a server (the stream, the tool calls run by Pydantic AI on the Workbench, the conversation saved)."""

import json
from functools import cached_property

from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaThinkingPart, DeltaToolCall, FunctionModel

from tiger.llm import Client, Settings


class Tools(Client):
    """An LLM that works with tools: each turn is a list of (tool, arguments), or a text with no call. thinking: a
    thought streamed before each answer."""

    def __init__(self, *turns, thinking: str = ""):
        super().__init__(Settings(model="scripted", url=""))
        self.turns = list(turns)
        self.thinking = thinking
        self.questions: list[str] = []  # the user's messages (the opening, reminders), one per turn that has some
        self.results: list[str] = []  # what the tools gave, in order
        self.offered: list[list[str]] = []  # the tools offered at each turn

    @cached_property
    def model(self) -> FunctionModel:
        return FunctionModel(stream_function=self._stream, model_name="scripted")

    def tool_result(self, name: str, text: str) -> None:
        self.results.append(text)

    def next_turn(self, messages, info: AgentInfo):
        """The planned turn, after noting what the model is asked and offered."""
        last = messages[-1]
        if isinstance(last, ModelRequest):
            said = [str(p.content) for p in last.parts if isinstance(p, UserPromptPart)]
            if said:
                self.questions.append("\n\n".join(said))
        self.offered.append([t.name for t in info.function_tools])
        return self.turns.pop(0)

    async def _stream(self, messages, info: AgentInfo):
        planned = self.next_turn(messages, info)
        if self.thinking:
            for word in self.thinking.split(" "):
                yield {0: DeltaThinkingPart(content=word + " ")}
        if isinstance(planned, str):
            yield planned
            return
        for i, (name, arguments) in enumerate(planned):
            yield {i + 1: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=f"call-{i}")}
