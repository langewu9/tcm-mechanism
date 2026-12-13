"""Score untuned loopback ZhongJing, bypassing application rules and answer fallback."""
import argparse
import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path

from protocol import (FIELDS, MODEL, OPTIONS, PARSE_GRAMMAR, digest, encode, intent,
                      read_rows, setup_project)

WEIGHTS = "2fdd3a92a4e97a757434d1179d309bba1e2da750e555021c8a4fcdd33dd02c9e"
COPY_TASKS = ("field", "visit")
BASE = "http://127.0.0.1:8086/v1/"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def stream_copy(events, material):
    # Match only against lines already visible to the model. Never use the target label
    # to constrain decoding. A mismatched prefix cannot be repaired by appending tokens.
    lines = [line.split("：", 1)[1] for line in material.split("\n")[1:]]
    text = ""
    for event in events:
        if not event.startswith(b"data:"):
            continue
        data = event[5:].strip()
        if data == b"[DONE]":
            break
        part = json.loads(data)
        if part.get("model") != MODEL:
            raise RuntimeError("Unexpected streaming model")
        choice = part["choices"][0]
        delta = choice["delta"]
        if delta.get("refusal"):
            return {"message": {"content": None}, "finish_reason": "refusal"}
        text += delta.get("content") or ""
        if choice.get("finish_reason"):
            return {"message": {"content": text}, "finish_reason": choice["finish_reason"]}
        if not any(line.startswith(text.strip()) for line in lines):
            return {"message": {"content": None}, "finish_reason": "mismatch"}
    raise RuntimeError("Incomplete generation stream")


def call(path, key, payload=None):
    req = urllib.request.Request(BASE + path, headers={"Content-Type": "application/json",
                                 "Authorization": "Bearer " + key},
                                 data=None if payload is None else json.dumps(payload).encode())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=90) as response:
        if payload and payload.get("stream"):
            choice = stream_copy(response, payload["messages"][1]["content"])
            return {"model": MODEL, "choices": [choice]}
        return json.loads(response.read(65536))


def request(row):
    system, user, _ = row["messages"]
    if row["task"] in COPY_TASKS:
        # A shared budget for every item, independent of gold length. No answer grammar.
        return {"model": MODEL, "messages": [system, user], "temperature": 0, "max_tokens": 512, "stream": True}
    if row["task"] == "intent":
        grammar = PARSE_GRAMMAR
    else:
        from apps.core.services.zhongjing import format_id_request
        case = json.loads(user["content"])
        prompt, material, params = format_id_request(case["问题"], {k: (v, "") for k, v in case["原句"].items()})
        if system["content"] != prompt or user["content"] != material:
            raise ValueError("selector protocol drift")
        grammar = params["grammar"]
    return {"model": MODEL, "messages": [system, user], "grammar": grammar, "temperature": 0, "max_tokens": 48}


def classify(row, choice):
    if row["task"] in COPY_TASKS and choice.get("finish_reason") == "mismatch":
        return "mismatch"
    content = choice["message"].get("content")
    if not isinstance(content, str) or choice.get("finish_reason") != "stop" or choice["message"].get("refusal"):
        return None
    txt = content.strip()
    if row["task"] in COPY_TASKS:
        # Store no additional copies of generated patient text.
        return digest(txt) if txt else None
    if row["task"] == "intent":
        values = txt.split("|")
        return txt if len(values) == len(FIELDS) and all(v in opt for v, opt in zip(values, OPTIONS)) else None
    from apps.core.services.zhongjing import checked_quote_ids, CaseModelUnavailable
    options = json.loads(row["messages"][1]["content"])["原句"]
    try:
        checked_quote_ids(txt, {k: (v, k) for k, v in options.items()})
    except CaseModelUnavailable:
        return None
    return txt


def validate_copy(row):
    field = row["task"] == "field"
    by, target = ("field", "column") if field else ("stage", "stage")
    sources = row["sources"]
    if len(sources) not in ((2, 3) if field else (2,)):
        raise ValueError("Unexpected number of source lines")
    # The streaming comparison relies on one literal source per line with a unique label.
    for source in sources:
        label, text = source[by], source["text"]
        if (not label or label != label.strip() or "：" in label or label.splitlines() != [label]
                or not text or text != text.strip() or text.splitlines() != [text]):
            raise ValueError("Expected a nonempty, trimmed single-line source and label")
    if len({s[by] for s in sources}) != len(sources) or len({s["text"] for s in sources}) != len(sources):
        raise ValueError("Ambiguous source lines")
    if len({s["group"] for s in sources}) != 1 or len({s["doc"] for s in sources}) != (1 if field else 2):
        raise ValueError("Wrong case or visit grouping")
    matches = [s["text"] for s in sources if s[by] == row[target]]
    prompt = row["messages"][1]["content"]
    question, _, material = prompt.partition("\n")
    if row[target] not in question or matches != [row["messages"][2]["content"]]:
        raise ValueError("Target does not match the requested source line")
    if material != "\n".join(s[by] + "：" + s["text"] for s in sources):
        raise ValueError("Source material mismatch")


def cases_for(directory, task):
    name = ("test" if task in ("intent", "quote", *COPY_TASKS) else task) + ".jsonl"
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    source = directory / name
    if hashlib.sha256(source.read_bytes()).hexdigest() != manifest["files"][name]:
        raise ValueError("Frozen input changed")
    kind = "quote" if task in ("control", "rotate") else task
    rows = [r for r in read_rows(source) if r["task"] == kind]
    if task in COPY_TASKS:
        for row in rows:
            validate_copy(row)
    if task == "intent":
        from intent_cases import TEST_QUERIES
        if rows != [intent(row) for row in TEST_QUERIES]:
            raise ValueError("Frozen intent labels changed")
    if not rows or len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Empty or duplicate evaluation items")
    if name == "test.jsonl" and len(rows) != manifest["partitions"]["test"]["tasks"][kind]:
        raise ValueError("Frozen task count changed")
    return rows


def identity(row):
    return {"id": row["id"], "item_sha256": digest(encode(row)),
            "request_sha256": digest(encode(request(row))), "weights_sha256": WEIGHTS, "model": MODEL}


def verify_run(rows, done, *, partial=False):
    if (len(done) > len(rows) or (not partial and len(done) != len(rows))
            or any(any(saved.get(k) != v for k, v in identity(row).items()) for row, saved in zip(rows, done))):
        raise ValueError("Incomplete run or mismatched inputs, model or requests")


def run(rows, output, key_file):
    key = key_file.read_text().strip()
    if [x["id"] for x in call("models", key)["data"]] != [MODEL]:
        raise RuntimeError("Unexpected model on local port")
    if output.is_symlink():
        raise ValueError("Expected a private prediction file")
    done = read_rows(output) if output.exists() else []
    verify_run(rows, done, partial=True)
    with output.open("a", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)
        for n, row in enumerate(rows[len(done):], len(done) + 1):
            t = time.monotonic()
            res = call("chat/completions", key, request(row))
            if res.get("model") != MODEL:
                raise RuntimeError("model alias mismatch")
            choice = res["choices"][0]
            value = classify(row, choice)
            record = dict(identity(row), prediction=value, seconds=round(time.monotonic() - t, 3))
            if row["task"] in COPY_TASKS:
                record["truncated"] = choice.get("finish_reason") == "length"
            f.write(encode(record) + "\n")
            f.flush()
            if n % 10 == 0 or n == len(rows):
                print(f"{output.name}: {n}/{len(rows)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["intent", "quote", "rotate", "control", *COPY_TASKS])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--model-dir", type=Path, default=Path.home()/".local/share/yuanzhi-models/zhongjing-3-1.5b-v2")
    args = parser.parse_args()
    os.umask(0o077)
    if args.directory.resolve().is_relative_to(Path(__file__).resolve().parents[2]) or args.directory.stat().st_mode & 0o077:
        raise ValueError("Expected a private directory outside the repository")
    setup_project()
    cases = cases_for(args.directory, args.task)
    with (args.model_dir/(MODEL + "-Q8_0.gguf")).open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    if sha != WEIGHTS:
        raise RuntimeError("Original linked Q8_0 checkpoint required")
    run(cases, args.directory/(args.task + ".predictions.jsonl"), args.model_dir/"service.key")
