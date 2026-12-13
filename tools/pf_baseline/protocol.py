"""Offline supervised examples. Only the messages (never the provenance) go to the model."""
import hashlib
import json
import os
from pathlib import Path

FIELDS = ["病名", "症状", "限定", "诊次", "极性"]
OPTIONS = [
    ["肺纤维化", "未指定"],
    ["干咳", "气短", "咳嗽", "咳痰", "胸闷", "乏力", "发热", "失眠"],
    ["活动后", "夜间", "未指定"],
    ["初诊", "复诊", "未指定"],
    ["肯定", "否定"],
]
PARSE_PROMPT = (
    "提取医案查询条件，依次输出病名|症状|限定|诊次|极性。每项只能选一项。"
    + "。".join(k + "可选" + "、".join(v) for k, v in zip(FIELDS, OPTIONS))
    + "。保留明确条件，不推断病种、时序或诊次。IPF归入肺纤维化。否定指明确要求症状不存在。只输出一行。"
)
PARSE_GRAMMAR = 'root ::= ' + ' "|" '.join(
    "(" + " | ".join(json.dumps(x, ensure_ascii=False) for x in options) + ")" for options in OPTIONS
)
MODEL = "ZhongJing-3-1.5B-V2"


def digest(data):
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sample(task, system, user, answer, **meta):
    messages = [{"role": role, "content": value} for role, value in
                zip(("system", "user", "assistant"), (system, user, answer))]
    return {"id": digest(encode(messages[:2]))[:20], "task": task, "messages": messages, **meta}


def intent(row):
    q, *labels = row
    if len(labels) != len(FIELDS) or not all(v in opts for v, opts in zip(labels, OPTIONS)):
        raise ValueError("unknown intent label")
    return sample("intent", PARSE_PROMPT, q, "|".join(labels))


def private_write(path, text):
    with Path(path).open("x", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(text)


def read_rows(path):
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_rows(path, rows):
    private_write(path, "".join(encode(row) + "\n" for row in rows))


def setup_project():
    # Use the exact selector prompt & output contract without opening either application DB.
    import sys
    import django
    from django.conf import settings
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python_app"))
    if not settings.configured:
        settings.configure(
            INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth",
                            "apps.core", "apps.case_rag", "apps.sources", "apps.proteomics"],
            DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
            DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
        )
        django.setup()
