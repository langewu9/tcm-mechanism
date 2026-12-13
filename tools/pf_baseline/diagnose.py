"""Fixed, paired diagnostics for the local Q8 baseline. No production imports or writes."""
import argparse
import hashlib
import json
import json
import os
from pathlib import Path

from evaluate import WEIGHTS, call, cases_for, classify, request
from protocol import MODEL, digest, encode, read_rows, setup_project

MODEL_DIR = Path.home() / ".local/share/yuanzhi-models/zhongjing-3-1.5b-v2"
EXAMPLES = (
    ("找一下肺纤维化记录，要求初诊时患者自述咳痰。", "肺纤维化|咳痰|未指定|初诊|肯定"),
    ("请检索医案，否认夜间发热的有哪些？", "未指定|发热|夜间|未指定|否定"),
    ("帮我找病例，摘出复诊时病人自述活动后胸闷的原话。", "未指定|胸闷|活动后|复诊|肯定"),
    ("找一下记录，要求患者自述失眠。", "未指定|失眠|未指定|未指定|肯定"),
)
INTENT = ("examples", "binary", "free")
COPY = ("field", "visit")
ARMS = (*INTENT, *COPY, "selector")


def inputs(directory, arm):
    task = "intent" if arm in INTENT else "quote" if arm == "selector" else arm
    rows = cases_for(directory, task)
    if arm == "examples":
        source = directory / "train.jsonl"
        expected = json.loads((directory / "manifest.json").read_text("utf-8"))["files"][source.name]
        if hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            raise ValueError("Training split changed")
        train = {(row["messages"][1]["content"], row["messages"][2]["content"])
                 for row in read_rows(source) if row["task"] == "intent"}
        if not set(EXAMPLES) <= train or any(r["messages"][1]["content"] in dict(EXAMPLES) for r in rows):
            raise ValueError("Examples must come from training only")
    if arm in COPY:
        # Sample one item per group, before looking at any response.
        distinct = {}
        for row in sorted(rows, key=lambda r: digest("pf-copy-control-v1:" + r["id"])):
            distinct.setdefault(row["sources"][0]["group"], row)
        return list(distinct.values())[:12]
    return rows


def payload(row, arm):
    body = request(row)
    system, user = body["messages"]
    if arm == "examples":
        examples = "\n".join(q + "\n" + a for q, a in EXAMPLES)
        body["messages"] = [dict(system, content=system["content"] + "\n示例：\n" + examples), user]
    elif arm == "binary":
        instruction = ("只判断检索问题要求的症状是否存在。要求有症状或提到该症状，答肯定。"
                       "明确要求没有该症状或否认该症状，答否定。只输出肯定或否定。")
        body["messages"] = [dict(system, content=instruction), user]
        body["grammar"] = 'root ::= "肯定" | "否定"'
    elif arm == "free":
        del body["grammar"]
    elif arm in COPY:
        del body["stream"]
        body["max_tokens"] = 128
    elif arm == "selector":
        instruction = ("逐行检查原句。只选同一行逐字含有问题中两个引号内词语的那一行。"
                       "只含其中一个词的不选。仅输出唯一的编号，找不到则只输出未提及。")
        body["messages"] = [dict(system, content=instruction), user]
    else:
        raise ValueError("Unknown arm")
    return body


def measure(row, arm, choice):
    """Never write response text. Only compare to the target after inference."""
    answer = row["messages"][2]["content"]
    message = choice["message"]
    text = (message.get("content") or "").strip()
    stopped = choice.get("finish_reason") == "stop" and not message.get("refusal")
    result = {"cut": choice.get("finish_reason") == "length"}
    if arm in COPY:
        other = [s["text"] for s in row["sources"] if s["text"] != answer]
        result.update(exact=bool(stopped and text == answer), contains=answer in text,
                      other=any(line in text for line in other))
    elif arm == "binary":
        result.update(pred=text if stopped and text in ("肯定", "否定") else None)
    else:
        result.update(pred=classify(row, choice))
    return result


def bind(row, arm):
    return {"id": row["id"], "item_sha256": digest(encode(row)), "weights_sha256": WEIGHTS,
            "request_sha256": digest(encode(payload(row, arm))), "arm": arm}


def checked(directory, out, arm, partial=False):
    rows = inputs(directory, arm)
    dest = out / (arm + ".diagnostic.jsonl")
    if dest.is_symlink():
        raise ValueError("No symlinks in diagnostic outputs")
    records = read_rows(dest) if dest.exists() else []
    if not rows or len(records) > len(rows) or (not partial and len(rows) != len(records)):
        raise ValueError("Missing or excess answers")
    for row, record in zip(rows, records):
        if any(record.get(k) != v for k, v in bind(row, arm).items()):
            raise ValueError("Changed data, model or request")
    return rows, records, dest


def run(directory, out, arms):
    with (MODEL_DIR / (MODEL + "-Q8_0.gguf")).open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != WEIGHTS:
            raise ValueError("Unexpected weights")
    key = (MODEL_DIR / "service.key").read_text().strip()
    if [m["id"] for m in call("models", key)["data"]] != [MODEL]:
        raise RuntimeError("Different model served")
    for arm in arms:
        rows, done, dest = checked(directory, out, arm, partial=True)
        with dest.open("a", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o600)
            for i, row in enumerate(rows[len(done):], len(done) + 1):
                res = call("chat/completions", key, payload(row, arm))
                if res.get("model") != MODEL:
                    raise RuntimeError("Unexpected model alias")
                metrics = measure(row, arm, res["choices"][0])
                f.write(encode({**bind(row, arm), **metrics}) + "\n")
                f.flush()
                if i % 12 == 0 or i == len(rows):
                    print(arm, i, "/", len(rows), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("arms", choices=ARMS, nargs="+")
    args = p.parse_args()
    os.umask(0o077)
    if args.out.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Keep diagnostics outside project")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.out.stat().st_mode & 0o077:
        raise ValueError("Private output directory required")
    setup_project()
    run(args.directory, args.out, args.arms)
