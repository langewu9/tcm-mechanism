from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings


class DTIPredictorUnavailable(RuntimeError):
    pass


class DTIPredictionInputError(ValueError):
    pass


def _bridge_request(path: str, *, query: dict | None = None, body: dict | None = None, timeout: int = 20) -> dict:
    base_url = getattr(settings, "DTI_PREDICTOR_BASE_URL", "").rstrip("/")
    token = getattr(settings, "DTI_PREDICTOR_TOKEN", "")
    if not base_url or not token:
        raise DTIPredictorUnavailable("本机尚未启动靶点预测模型服务。")
    url = f"{base_url}{path}"
    if query:
        url = f"{url}?{urlencode(query)}"
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = Request(url, data=data, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        **({"Content-Type": "application/json; charset=utf-8"} if data is not None else {}),
    })
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = {}
        if exc.code == 400:
            raise DTIPredictionInputError(payload.get("error") or "预测参数不符合要求。") from exc
        raise DTIPredictorUnavailable("靶点预测模型服务暂不可用。") from exc
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise DTIPredictorUnavailable("无法连接本机靶点预测模型服务，请确认服务已启动。") from exc


def search_compounds(query: str, limit: int = 15) -> dict:
    return _bridge_request("/v1/compounds", query={"q": query, "limit": limit})


def search_targets(query: str, limit: int = 20) -> dict:
    return _bridge_request("/v1/targets", query={"q": query, "limit": limit})


def get_prediction_metadata() -> dict:
    return _bridge_request("/health")


def run_dti_prediction(parameters: dict) -> dict:
    return _bridge_request("/v1/predict", body={
        "compoundIds": parameters["compoundIds"],
        "targetAccessions": parameters.get("targetAccessions", []),
        "topN": parameters.get("topN", 100),
    }, timeout=1000)
