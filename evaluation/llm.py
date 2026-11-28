"""Cached structured model calls for the audit and labeling scripts.

Every request and answer is stored in ``cache.jsonl`` next to the outputs.
A rerun with the same model, prompts, and schema reuses the stored answer, so
committed outputs can be reproduced exactly and an interrupted run resumes.
Delete the cache file to ask the model again.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel

AGENT_DEFAULT_MODEL = "gpt-5.4-mini"

Transport = Callable[[str, str, type[BaseModel]], dict[str, Any]]


def check_model(model: str) -> None:
    """The labeling model must differ from the agent's, so it does not grade itself."""
    agent_model = os.getenv("RETAIL_AGENT_MODEL") or AGENT_DEFAULT_MODEL
    if not model:
        raise SystemExit("Pass --model (a model different from the agent's).")
    if model == agent_model:
        raise SystemExit(f"--model {model} is the agent's model; use a different one.")


def openai_transport(model: str) -> Transport:
    from langchain_openai import ChatOpenAI
    from langchain_core.exceptions import OutputParserException
    from pydantic import ValidationError

    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY first.")
    chat = ChatOpenAI(model=model)

    def call(system: str, user: str, schema: type[BaseModel]) -> dict[str, Any]:
        runnable = chat.with_structured_output(schema, method="function_calling", strict=False)
        messages = [("system", system), ("user", user)]
        try:
            answer = runnable.invoke(messages)
        except (ValidationError, OutputParserException):
            messages[0] = ("system", system + " Your previous output did not match the "
                           "schema. Return valid structured fields only.")
            answer = runnable.invoke(messages)
        return answer.model_dump()

    return call


class CachedLLM:
    def __init__(self, model: str, out_dir: Path, transport: Transport | None = None):
        self.model = model
        self.path = out_dir / "cache.jsonl"
        out_dir.mkdir(parents=True, exist_ok=True)
        self.cache: dict[str, dict] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    record = json.loads(line)
                    self.cache[record["key"]] = record
        self._transport = transport
        self.calls = 0

    def ask(self, task_id: str, system: str, user: str, schema: type[BaseModel]) -> dict[str, Any]:
        key = hashlib.sha256(json.dumps(
            [self.model, schema.__name__, json.dumps(schema.model_json_schema(), sort_keys=True),
             system, user]).encode("utf-8")).hexdigest()
        if key in self.cache:
            return self.cache[key]["output"]
        if self._transport is None:
            self._transport = openai_transport(self.model)
        output = self._transport(system, user, schema)
        record = {"key": key, "task_id": task_id, "model": self.model,
                  "schema": schema.__name__, "system": system, "user": user,
                  "output": output, "created_at": datetime.now(timezone.utc).isoformat()}
        with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        self.cache[key] = record
        self.calls += 1
        return output


def model_dir(root: Path, model: str) -> Path:
    """Output folder for one model; the name is made safe for any file system."""
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in model)
    return root / safe


def run_metadata(model: str, prompt_version: str, inputs: dict[str, str], **extra) -> dict:
    try:
        from importlib.metadata import version
        packages = {p: version(p) for p in ("langchain-openai", "langchain-core")}
    except Exception:  # package metadata is informational only
        packages = {}
    return {"model": model, "prompt_version": prompt_version, "input_sha256": inputs,
            "packages": packages, "finished_at": datetime.now(timezone.utc).isoformat(),
            **extra}
