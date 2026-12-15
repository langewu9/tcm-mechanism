"""Local inference bridge for the published DeepDTA KIBA benchmark model."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen


ROOT = Path(os.environ.get("DTI_PREDICTOR_ROOT", r"D:\DTL-SRNet\DTI"))
DATA = ROOT / "data" / "full_tcm_multisource" / "processed"
SERVICE_ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = Path(os.environ.get("DTI_PREDICTOR_MODEL_DIR", SERVICE_ROOT / "models" / "deepdta"))
MODEL_PATH = MODEL_DIR / "combined_kiba.h5"
KIBA_TARGETS_PATH = MODEL_DIR / "kiba_proteins.json"
TOKEN = os.environ.get("DTI_PREDICTOR_TOKEN", "")
PORT = int(os.environ.get("DTI_PREDICTOR_PORT", "8122"))
MAX_PAIRS = 20_000
MODEL_ID = "DeepDTA-KIBA"
MODEL_LABEL = "DeepDTA（KIBA）"
BENCHMARK_TARGET_COUNT = 229

ASSETS = {
    MODEL_PATH: (
        "https://raw.githubusercontent.com/Kasthuribharathi/Deepdta/master/pretrained_models/combined_kiba.h5",
        "41e24c34ac73fdb e8ea11e148541cab21ed4bdf2efaf43dcaf2266873d9515ff".replace(" ", ""),
    ),
    KIBA_TARGETS_PATH: (
        "https://raw.githubusercontent.com/Kasthuribharathi/Deepdta/master/DeepDTA/data/kiba/proteins.txt",
        "2ba9dbc2959d88b0740aaf28828c4c611c2dbd1c2019547eb2ec1c3daa192604",
    ),
}

if len(TOKEN) < 48:
    raise RuntimeError("DTI_PREDICTOR_TOKEN must contain at least 48 characters")


def ensure_asset(path: Path, url: str, expected_sha256: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected_sha256:
        return
    temporary = path.with_suffix(path.suffix + ".download")
    digest = hashlib.sha256()
    try:
        with urlopen(url, timeout=120) as response, temporary.open("wb") as output:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                digest.update(block)
                output.write(block)
        if digest.hexdigest() != expected_sha256:
            raise RuntimeError(f"Checksum mismatch for DeepDTA asset: {path.name}")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


for asset_path, (asset_url, asset_hash) in ASSETS.items():
    ensure_asset(asset_path, asset_url, asset_hash)

# DeepDTA's published implementation uses these 1-based character maps.
# Zero is reserved for right-padding in the Keras embedding layers.
SMILES_ALPHABET = (
    "(", ".", "0", "2", "4", "6", "8", "@", "B", "D", "F", "H", "L", "N", "P", "R",
    "T", "V", "Z", "\\", "b", "d", "f", "h", "l", "n", "r", "t", "#", "%", ")", "+",
    "-", "/", "1", "3", "5", "7", "9", "=", "A", "C", "E", "G", "I", "K", "M", "O",
    "S", "U", "W", "Y", "[", "]", "a", "c", "e", "g", "i", "m", "o", "s", "u", "y",
)
SMILES_CHAR_TO_ID = {character: index + 1 for index, character in enumerate(SMILES_ALPHABET)}
PROTEIN_ALPHABET = (
    "A", "C", "B", "E", "D", "G", "F", "I", "H", "K", "M", "L", "O", "N", "Q", "P",
    "S", "R", "U", "T", "W", "V", "Y", "X", "Z",
)
PROTEIN_CHAR_TO_ID = {character: index + 1 for index, character in enumerate(PROTEIN_ALPHABET)}

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "-1")
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import tensorflow as tf  # noqa: E402
from tensorflow.keras.models import load_model  # noqa: E402

threads = max(1, min(8, int(os.environ.get("DTI_PREDICTOR_THREADS", "4"))))
tf.config.threading.set_intra_op_parallelism_threads(threads)
tf.config.threading.set_inter_op_parallelism_threads(1)


def encode_sequence(value: str, char_to_id: dict[str, int], max_length: int, *, protein: bool = False) -> np.ndarray:
    text = str(value).strip().upper() if protein else str(value).strip()
    result = np.zeros(max_length, dtype=np.int32)
    for index, character in enumerate(text[:max_length]):
        char_id = char_to_id.get(character)
        if char_id is None and protein:
            char_id = PROTEIN_CHAR_TO_ID["X"]
        if char_id is None:
            raise ValueError(f"字符“{character}”不在 DeepDTA 的输入词表中。")
        result[index] = char_id
    return result


compound_frame = pd.read_csv(DATA / "full_tcm_compound_master.csv.gz")
target_frame = pd.read_csv(DATA / "full_tcm_target_master.csv.gz")
kiba_target_sequences = set(json.loads(KIBA_TARGETS_PATH.read_text(encoding="utf-8")).values())

anchored = compound_frame["tcm_anchored"].astype(str).str.strip().str.lower().isin({"true", "1", "yes"})
has_smiles = compound_frame["canonical_smiles"].fillna("").astype(str).str.strip().ne("")
compound_frame = compound_frame.loc[anchored & has_smiles].copy()
compound_frame["canonical_smiles"] = compound_frame["canonical_smiles"].fillna("").astype(str).str.strip()
compound_frame = compound_frame[
    compound_frame["canonical_smiles"].str.len().between(1, 100)
    & compound_frame["canonical_smiles"].map(lambda value: set(value).issubset(SMILES_CHAR_TO_ID))
].drop_duplicates("compound_id").reset_index(drop=True)

target_frame = target_frame.dropna(subset=["accession", "sequence"]).copy()
target_frame["accession"] = target_frame["accession"].astype(str).str.strip()
target_frame["sequence"] = target_frame["sequence"].astype(str).str.strip().str.upper()
target_frame = target_frame[
    target_frame["sequence"].ne("") & target_frame["sequence"].isin(kiba_target_sequences)
].drop_duplicates("sequence").drop_duplicates("accession").reset_index(drop=True)
if target_frame.empty:
    raise RuntimeError("No local human target sequence exactly matches the DeepDTA KIBA training panel")

for column in ("preferred_name", "herb_names", "source_databases"):
    if column in compound_frame:
        compound_frame[column] = compound_frame[column].fillna("").astype(str)
for column in ("gene_symbol", "description"):
    if column in target_frame:
        target_frame[column] = target_frame[column].fillna("").astype(str)

protein_inputs = np.stack([
    encode_sequence(sequence, PROTEIN_CHAR_TO_ID, 1000, protein=True)
    for sequence in target_frame["sequence"].tolist()
])
device = "/CPU:0"
with tf.device(device):
    model = load_model(MODEL_PATH, compile=False)
if model.input_shape != [(None, 100), (None, 1000)] or model.output_shape != (None, 1):
    raise RuntimeError(f"Unexpected DeepDTA KIBA model shape: {model.input_shape} -> {model.output_shape}")
inference_lock = threading.Lock()


def json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def metadata() -> dict:
    return {
        "model": MODEL_LABEL,
        "modelId": MODEL_ID,
        "benchmark": "KIBA",
        "benchmarkTargetCount": BENCHMARK_TARGET_COUNT,
        "targetCount": len(target_frame),
        "compoundCount": len(compound_frame),
        "scoreMetric": "KIBA 变换评分",
        "scoreDirection": "higher_is_stronger",
        "scopeNote": "仅开放与 KIBA 训练集氨基酸序列完全一致的本地人源靶点。中药来源化合物可能超出训练化学空间。",
    }


def compound_result(row) -> dict:
    return {
        "compoundId": str(row.compound_id),
        "name": str(row.preferred_name or row.compound_id),
        "herbNames": str(row.herb_names or ""),
        "sourceDatabases": str(row.source_databases or ""),
    }


def target_result(row) -> dict:
    return {
        "accession": str(row.accession),
        "geneSymbol": str(row.gene_symbol or ""),
        "description": str(row.description or ""),
    }


def score_compound(compound, targets: pd.DataFrame, top_n: int) -> list[dict]:
    smiles = str(compound.canonical_smiles)
    smiles_vector = encode_sequence(smiles, SMILES_CHAR_TO_ID, 100)
    target_positions = targets.index.to_numpy(dtype=np.int64)
    target_batch = protein_inputs[target_positions]
    smiles_batch = np.repeat(smiles_vector[np.newaxis, :], len(targets), axis=0)
    with tf.device(device):
        predictions = model([smiles_batch, target_batch], training=False).numpy().reshape(-1)
    if len(predictions) != len(targets) or not np.isfinite(predictions).all():
        raise RuntimeError("DeepDTA returned invalid affinity scores")

    # DeepDTA uses the transformed KIBA labels from its benchmark data; higher
    # values indicate stronger predicted affinity on that training scale.
    order = np.argsort(-predictions, kind="stable")[: min(top_n, len(targets))]
    name = str(compound.preferred_name or compound.compound_id)
    herbs = str(compound.herb_names or "")
    rows = []
    for rank, target_position in enumerate(order, start=1):
        row = targets.iloc[int(target_position)]
        rows.append({
            "rank": rank,
            "compoundId": str(compound.compound_id),
            "compoundName": name,
            "herbNames": herbs,
            "accession": str(row.accession),
            "geneSymbol": str(row.gene_symbol or ""),
            "description": str(row.description or ""),
            "score": round(float(predictions[target_position]), 6),
        })
    return rows


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalDTIBridge/2.0"

    def _send(self, status: int, payload: object) -> None:
        body = json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied, "Bearer " + TOKEN):
            self._send(401, {"error": "unauthorized"})
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized():
            return
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        query = params.get("q", [""])[0].strip()[:160]
        try:
            limit = min(25, max(1, int(params.get("limit", ["15"])[0])))
        except ValueError:
            limit = 15

        if parsed.path == "/health":
            self._send(200, {"status": "ok", **metadata()})
            return
        if parsed.path == "/v1/compounds":
            frame = compound_frame
            if query:
                mask = (
                    frame["preferred_name"].fillna("").astype(str).str.contains(query, case=False, regex=False)
                    | frame["herb_names"].fillna("").astype(str).str.contains(query, case=False, regex=False)
                    | frame["compound_id"].fillna("").astype(str).str.contains(query, case=False, regex=False)
                )
                frame = frame.loc[mask]
            columns = ["compound_id", "preferred_name", "herb_names", "source_databases"]
            self._send(200, {"count": min(len(frame), limit), "results": [compound_result(row) for row in frame[columns].head(limit).itertuples(index=False)]})
            return
        if parsed.path == "/v1/targets":
            frame = target_frame
            if query:
                mask = (
                    frame["accession"].str.contains(query, case=False, regex=False)
                    | frame["gene_symbol"].fillna("").astype(str).str.contains(query, case=False, regex=False)
                    | frame["description"].fillna("").astype(str).str.contains(query, case=False, regex=False)
                )
                frame = frame.loc[mask]
            columns = ["accession", "gene_symbol", "description"]
            self._send(200, {"count": min(len(frame), limit), "results": [target_result(row) for row in frame[columns].head(limit).itertuples(index=False)]})
            return
        self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            return
        if urlparse(self.path).path != "/v1/predict":
            self._send(404, {"error": "not_found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 256 * 1024:
                self._send(413, {"error": "预测参数超出大小限制。"})
                return
            request = json.loads(self.rfile.read(length).decode("utf-8"))
            compound_ids = list(dict.fromkeys(str(item) for item in request.get("compoundIds", [])))
            target_ids = list(dict.fromkeys(str(item) for item in request.get("targetAccessions", [])))
            top_n = min(200, max(1, int(request.get("topN", 100))))
            if not 1 <= len(compound_ids) <= 3:
                raise ValueError("请选择 1–3 个中药来源化合物。")
            compounds = compound_frame[compound_frame["compound_id"].astype(str).isin(compound_ids)]
            if len(compounds) != len(compound_ids):
                raise ValueError("部分化合物不在 DeepDTA 可处理的中药来源结构库中，请重新搜索。")
            targets = target_frame if not target_ids else target_frame[target_frame["accession"].isin(target_ids)]
            if len(targets) != (len(target_frame) if not target_ids else len(target_ids)):
                raise ValueError("靶点不在 DeepDTA KIBA 基准的同序列人源靶点范围内，请重新选择。")
            pair_count = len(compounds) * len(targets)
            if pair_count > MAX_PAIRS:
                raise ValueError(f"组合数为 {pair_count:,}，超过单次 {MAX_PAIRS:,} 组上限；请缩小化合物或靶点范围。")
            rows = []
            with inference_lock:
                for compound in compounds.itertuples(index=False):
                    rows.extend(score_compound(compound, targets, top_n))
            self._send(200, {
                **metadata(),
                "candidatePairCount": pair_count,
                "scoreMeaning": "DeepDTA 对 KIBA 变换评分的回归估计；分数越高表示模型预测的结合倾向越强。它不是概率或实验验证结论。",
                "results": rows,
            })
        except (ValueError, json.JSONDecodeError, KeyError, TypeError) as exc:
            self._send(400, {"error": str(exc)})
        except Exception:
            self._send(500, {"error": "DeepDTA 推理失败，请检查输入结构或稍后重试。"})

    def log_message(self, format: str, *args) -> None:
        print("%s - %s" % (self.address_string(), format % args), flush=True)


if __name__ == "__main__":
    server = ThreadingHTTPServer((os.environ.get("DTI_PREDICTOR_BIND", "0.0.0.0"), PORT), Handler)
    print(
        f"DeepDTA KIBA bridge ready on port {PORT}; {len(compound_frame)} compounds; "
        f"{len(target_frame)} exact-sequence targets",
        flush=True,
    )
    server.serve_forever()
