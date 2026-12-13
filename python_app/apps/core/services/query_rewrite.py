"""Opt-in, loopback-only vocabulary expansion for oral fibrosis queries."""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from django.conf import settings

from .case_analysis import CaseModelUnavailable, _NoRedirect, _model_message, configured_case_model_endpoint


logger = logging.getLogger(__name__)
REWRITE_TIMEOUT_SECONDS = 3
MAX_REWRITE_BYTES = 16_384
VOCABULARY = (
    "干咳", "气短", "气促", "呼吸困难", "乏力", "疲乏", "疲倦", "咳嗽", "胸闷", "口干", "咳痰",
    "纳差", "食欲不振", "食少", "腹胀", "胃胀", "便秘", "大便干结", "活动后", "劳累后", "步行后",
    "夜间", "夜晚", "入夜", "失眠", "睡眠差", "寐差", "睡眠不佳", "胸痛", "发热", "痰少",
    "干呕", "头晕", "口苦", "出汗", "咯血", "咽干", "恶心", "心悸",
)
TERM_GRAMMAR = 'root ::= "[" term ("," term){0,2} "]" | "[]"\nterm ::= ' + " | ".join(
    json.dumps(json.dumps(word, ensure_ascii=False), ensure_ascii=False) for word in VOCABULARY
)
PROTECTED = re.compile(
    r'["“”「」『』]|初诊|首诊|复诊|末诊|(?:第)?[一二三四五六七八九十\d]+诊|'
    r'上次|下次|本次就诊|前后对比|排除|否认|未见|未诉|未记录|无明显|从未|不伴|并无|'
    r'(?<!有)没有|并非|没有发生|阴性|不含|(?<![无有])无(?=[\u3400-\u9fff]{2,})|'
    r'单位|毫克|每剂|每次|\d|或者|或是|[或]|同一诊次'
)
ORAL_CUES = re.compile(
    r"怎么说|老是|不出|不上来|没力气|没劲|没精神|不下|不通|走动|动一动|晚上|睡觉|发堵|"
    r"嘴里|胸口堵|带出|胃口|肚子|不安稳|喘得|咳起来|觉得|说"
)
PRIVACY_CUES = re.compile(r"姓名|身份证|手机号|联系电话|家庭住址|就诊编号|住院号|电子邮箱|https?://|@")


def _rewrite_endpoint():
    if settings.ASSISTANT_MODEL_PROFILE != "zhongjing":
        return None
    endpoint = configured_case_model_endpoint(for_assistant=True)
    if not endpoint:
        return None
    base, name, _version = endpoint
    if urlsplit(base).hostname not in {"localhost", "127.0.0.1", "::1"}:
        return None
    if "zhongjing" not in name.casefold() or "1.5b" not in name.casefold():
        return None
    return endpoint


def query_rewrite_available() -> bool:
    return _rewrite_endpoint() is not None


def rewrite_query_terms(question: str) -> dict:
    """Return metadata, never the original question or raw model response."""
    text = question.strip()
    if (
        not 4 <= len(text) <= 220
        or re.search(r"[\r\n\t]", text)
        or PROTECTED.search(text)
        or PRIVACY_CUES.search(text)
        or not ORAL_CUES.search(text)
    ):
        return {"status": "not_needed"}

    endpoint = _rewrite_endpoint()
    if not endpoint:
        return {"status": "unavailable"}
    base, model, _version = endpoint
    body = {
        "model": model, "temperature": 0, "max_tokens": 44, "grammar": TERM_GRAMMAR,
        "messages": [
            {"role": "system", "content": (
                "把口语问题改写成不超过三个可检索的简短术语。只输出 JSON 字符串数组。"
                "只保留问题中确实存在的症状和时间条件，不添加推断。用空数组表示无法可靠改写。"
            )},
            {"role": "user", "content": text},
        ],
    }
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key := str(settings.CASE_MODEL_API_KEY or "").strip():
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        base + "/chat/completions", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST",
    )
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
        with opener.open(request, timeout=REWRITE_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_REWRITE_BYTES + 1)
        if len(raw) > MAX_REWRITE_BYTES:
            return {"status": "unavailable"}
        terms = json.loads(_model_message(json.loads(raw)))
        if (
            not isinstance(terms, list) or len(terms) > 3
            or any(not isinstance(term, str) or term not in VOCABULARY for term in terms)
        ):
            return {"status": "unavailable"}
    except (CaseModelUnavailable, OSError, ValueError, TypeError):
        # Never log the query, response, URL, or credentials.
        logger.info("Assistant query rewriting failed; using original retrieval")
        return {"status": "unavailable"}
    if not terms:
        return {"status": "no_terms"}
    return {"status": "applied", "terms": list(dict.fromkeys(terms))}
