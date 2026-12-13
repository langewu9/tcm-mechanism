#!/usr/bin/env python3
"""Build and query a private, optional DeepPulse dense index without network inference."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import sqlite3
import stat
import sys
import tempfile
import time
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MODEL_SHA256 = "a4c677fbe424c8c68361029616c7bcf94af12cc45e41dda96c279be8bfbefeb9"
MODEL_REPOSITORY = "WangLong213/DeepPulse-Embedding-m3"
MODEL_REVISION = "e9c0cb976139b259a6ab69edefdf4a1977fe3556"
MODEL_MANIFEST = {
    "model.safetensors": MODEL_SHA256,
    "config.json": "a5d514b3652c674781b24db3e014bdfb2a7a3dffeddc9c2bc84c2f2474287b4b",
    "tokenizer.json": "a80eef3a50e3a940a53d99f89171a61eea14648d5e001dc3e0b16d7e5eee4757",
    "tokenizer_config.json": "b87c8703482b0300d3da30e201519aa641f6a450f5eb5bf1e624afbf70c74d80",
    "special_tokens_map.json": "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
}
FORMAT_VERSION = 1
DIMENSION = 1024
MAX_QUERY_CHARS = 2000
MAX_BODY_BYTES = 16_384
MAX_SOURCE_JSON = 10 * 1024**2
MAX_ROWS = 12_000
MAX_CHARS_PER_ROW = 4_000
MAX_INDEX_BYTES = MAX_ROWS * (DIMENSION * 4 + 8) + 8192
CORPUS_SLUG = "curated-tcm-cases"
CHECKSUM = re.compile(r"[a-f0-9]{64}", re.ASCII)
# Store neither these strings nor any provenance, demographics, or source narrative in the index.
# SQLite JSON projection exposes only these clinic-relevant bounded fields to the encoder.
CLINICAL_FIELDS = (
    "疾病分型", "西医诊断", "中医病名", "西医病名", "疾病（中医）", "疾病（西医）",
    "第一中医诊断", "第一西医诊断", "主诉", "主要症状体征", "主诉症状", "症状标签",
    "中医信息采集-主诉", "刻下症", "中医信息采集-刻下症",
    "中医证型（原文）", "第一中医证型", "证型", "治法/治则", "治法治则", "治法",
    "方剂名称", "识别方剂", "处方", "方药（含剂量）", "具体药物", "药物标签",
)
CATEGORY_LABELS = {
    "pulmonary": "肺系", "fibrosis_test": "肺纤维化", "stroke": "脑系",
    "stomach": "脾胃系", "pharyngitis": "咽喉病", "general": "综合",
}


class TrialError(ValueError):
    pass


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def valid_version(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 120 and value == value.strip() and not any(
        ord(c) < 32 or ord(c) == 127 for c in value
    )


def valid_checksum(value) -> bool:
    return isinstance(value, str) and CHECKSUM.fullmatch(value) is not None


def valid_id(value) -> bool:
    return type(value) is int and 0 < value <= (1 << 63) - 1


class DeepPulse:
    def __init__(self, path: Path, threads: int):
        for name, expected in MODEL_MANIFEST.items():
            asset = path / name
            if not expected or not asset.is_file() or not hmac.compare_digest(file_sha256(asset), expected):
                raise TrialError("DeepPulse local assets do not match the pinned model")
        # No cached model guessing or downloads, even if the caller configured a remote HF endpoint.
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
        # Do not allow Auto* to discover additional files such as an unverified tokenizer model.
        extras = {item.name for item in path.iterdir()} - MODEL_MANIFEST.keys() - {"README.md", "LICENSE"}
        if extras:
            raise TrialError("Model directory must contain only the pinned DeepPulse assets")
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.torch = torch
        torch.set_num_threads(threads)
        torch.set_num_interop_threads(1)
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False, use_fast=True)
        self.model = AutoModel.from_pretrained(
            path, local_files_only=True, trust_remote_code=False,
            use_safetensors=True, dtype=torch.float32,
        ).eval()
        if self.model.config.model_type != "xlm-roberta" or self.model.config.hidden_size != DIMENSION:
            raise TrialError("Unexpected DeepPulse architecture")

    def encode(self, texts: list[str]):
        inputs = self.tokenizer(texts, return_tensors="pt", padding=True, truncation=True, max_length=320)
        with self.torch.inference_mode():
            pooled = self.model(**inputs).last_hidden_state[:, 0]
            return self.torch.nn.functional.normalize(pooled.float(), dim=1).cpu().numpy()


def json_records(path: Path, version: str | None, checksum: str | None, limit: int):
    if path.stat().st_size > MAX_SOURCE_JSON:
        raise TrialError("Synthetic JSON exceeds the input size cap")
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("documents") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items or len(items) > limit:
        raise TrialError("Synthetic JSON must have a bounded nonempty documents array")
    if not valid_version(version) or not valid_checksum(checksum):
        raise TrialError("Synthetic mode requires --release-version and lowercase SHA-256 --release-checksum")
    def rows():
        for item in items:
            if not isinstance(item, dict) or not valid_id(item.get("id")) or not isinstance(item.get("text"), str):
                raise TrialError("Each synthetic document must have a positive integer id and text")
            yield item["id"], item["text"][:MAX_CHARS_PER_ROW].strip()
    return version, checksum, rows()


def sqlite_release(db: sqlite3.Connection):
    row = db.execute(
        "select id, version, checksum_sha256 from case_rag_ragcorpusrelease "
        "where is_active = 1 and corpus_slug = ? order by created_at desc, id desc limit 1",
        (CORPUS_SLUG,),
    ).fetchone()
    if not row or not valid_id(row[0]) or not valid_version(row[1]) or not valid_checksum(row[2]):
        raise TrialError("No compatible active corpus release found in the selected database")
    return row


def sqlite_records(db: sqlite3.Connection, release_id: int, limit: int, sample: int | None):
    # Fixed SQL and vetted JSON keys only. Do not query the full source text or private metadata.
    projected = ", ".join(
        f"substr(json_extract(case when json_valid(structured_data) then structured_data else '{{}}' end, ?),1,1000)"
        for _ in CLINICAL_FIELDS
    )
    paths = tuple(f'$."{key}"' for key in CLINICAL_FIELDS)
    if sample is None:
        rows = db.execute(
            f"select id, category, {projected} from case_rag_casecorpusdocument "
            "where release_id = ? order by id limit ?", (*paths, release_id, limit + 1),
        )
    else:
        # Fixed, deterministic permutation within each category; no sampling of request data.
        rows = db.execute(
            "with ranked as (select id, row_number() over (partition by category "
            "order by ((id % 4294967291) * 104729) % 4294967291, id) as pick "
            "from case_rag_casecorpusdocument where release_id = ?) "
            f"select source.id, source.category, {projected} from case_rag_casecorpusdocument source "
            "join ranked on ranked.id=source.id where ranked.pick <= ? order by source.id limit ?",
            (release_id, *paths, sample, limit + 1),
        )
    for index, (doc_id, cat, *values) in enumerate(rows):
        if index >= limit:
            raise TrialError("Corpus exceeds the configured row cap; refusing a partial index")
        if not valid_id(doc_id):
            raise TrialError("Corpus has an invalid document ID")
        fields = []
        seen = set()
        for key, value in zip(CLINICAL_FIELDS, values):
            if isinstance(value, str) and (value := value.strip()) and value not in seen and value not in {"-", "无记录", "未记录", "不详"}:
                fields.append(f"{key}：{value}")
                seen.add(value)
        yield doc_id, "\n".join([CATEGORY_LABELS.get(cat, ""), *fields])[:MAX_CHARS_PER_ROW].strip() if fields else ""


def encode_rows(model: DeepPulse, rows, batch_size: int, *, progress: bool = True):
    import numpy as np

    vectors, ids, current, seen = [], [], [], set()
    skipped = 0
    def flush():
        if not current:
            return
        matrix = model.encode([item[1] for item in current])
        if matrix.shape != (len(current), DIMENSION) or not np.isfinite(matrix).all():
            raise TrialError("Encoder returned invalid vectors")
        vectors.append(matrix.astype(np.float32, copy=False))
        ids.extend(item[0] for item in current)
        current.clear()
        if progress and len(ids) % (batch_size * 16) == 0:
            print(f"Encoded {len(ids)} document rows", flush=True)

    for doc_id, text in rows:
        if doc_id in seen:
            raise TrialError("Duplicate source document ID")
        seen.add(doc_id)
        if not text:
            skipped += 1
            continue
        current.append((doc_id, text))
        if len(current) >= batch_size:
            flush()
    flush()
    if not vectors:
        raise TrialError("No eligible clinical rows were available for embedding")
    return np.asarray(ids, dtype=np.int64), np.concatenate(vectors), skipped


def write_index(path: Path, ids, vectors, version: str, checksum: str, partial: bool, replace: bool):
    import numpy as np

    if not path.parent.is_dir():
        raise TrialError("Create a private index directory before building")
    if path.is_symlink() or (path.exists() and not replace):
        raise TrialError("Output already exists; choose a fresh path or explicitly replace the index")
    fd, tmp = tempfile.mkstemp(prefix=".deeppulse-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as index:
            np.savez(index, ids=ids, vectors=vectors, format=np.int64(FORMAT_VERSION),
                     release_version=np.str_(version), release_checksum=np.str_(checksum),
                     model_sha256=np.str_(MODEL_SHA256), partial=np.bool_(partial))
            index.flush()
            os.fsync(index.fileno())
        if replace:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)  # Atomic publication with no silent overwrite.
    finally:
        Path(tmp).unlink(missing_ok=True)


class DenseIndex:
    def __init__(self, path: Path):
        import numpy as np

        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > MAX_INDEX_BYTES:
            raise TrialError("Index must be a bounded local regular file, mode 0600 or stricter")
        with path.open("rb") as stream:
            if os.fstat(stream.fileno()) != info:
                raise TrialError("Index changed while opening")
            with zipfile.ZipFile(stream) as zip_index:
                entries = zip_index.infolist()
                names = {"ids.npy", "vectors.npy", "format.npy", "release_version.npy", "release_checksum.npy", "model_sha256.npy", "partial.npy"}
                if len(entries) != len(names) or set(zip_index.namelist()) != names or sum(
                    item.file_size for item in entries
                ) > MAX_INDEX_BYTES or any(item.compress_type != zipfile.ZIP_STORED for item in entries):
                    raise TrialError("Unexpected index archive format")
                for entry in entries:
                    with zip_index.open(entry) as array:
                        if np.lib.format.read_magic(array) != (1, 0):
                            raise TrialError("Unexpected array format")
                        shape, _, dtype = np.lib.format.read_array_header_1_0(array, max_header_size=8192)
                        if dtype.hasobject or math.prod(shape) * dtype.itemsize != entry.file_size - array.tell():
                            raise TrialError("Array payload size does not match its header")
            stream.seek(0)
            with np.load(stream, allow_pickle=False) as index:
                fmt = index["format"]
                version = index["release_version"]
                checksum = index["release_checksum"]
                model = index["model_sha256"]
                partial = index["partial"]
                if any(item.shape != () for item in (fmt, version, checksum, model, partial)) or fmt.item() != FORMAT_VERSION or partial.dtype != np.bool_:
                    raise TrialError("Unexpected index metadata")
                if model.item() != MODEL_SHA256 or not valid_version(version.item()) or not valid_checksum(checksum.item()):
                    raise TrialError("Index model or release metadata is not compatible")
                self.version, self.checksum = version.item(), checksum.item()
                self.partial = partial.item()
                self.ids = index["ids"]
                self.vectors = index["vectors"]
        ids = self.ids
        if ids.ndim != 1 or not 1 <= len(ids) <= MAX_ROWS or ids.dtype != np.int64 or np.any(ids <= 0) or len(np.unique(ids)) != len(ids):
            raise TrialError("Invalid document IDs in index")
        if self.vectors.dtype != np.float32 or self.vectors.shape != (len(ids), DIMENSION):
            raise TrialError("Invalid embedding array in index")
        if not np.isfinite(self.vectors).all() or not np.allclose(np.linalg.norm(self.vectors, axis=1), 1, atol=2e-3):
            raise TrialError("Index vectors are not finite unit vectors")

    def search(self, vector, limit: int) -> list[int]:
        import numpy as np

        if vector.shape != (DIMENSION,) or not np.isfinite(vector).all():
            raise TrialError("Invalid encoded query")
        scores = self.vectors @ vector
        order = np.lexsort((self.ids, -scores))[:limit]
        return self.ids[order].tolist()


class LoopbackServer(HTTPServer):
    request_queue_size = 4

    def get_request(self):
        client, addr = super().get_request()
        client.settimeout(3)
        return client, addr

    def handle_error(self, request, client_address):
        # Never include request data (including the query) in exceptions or logs.
        print("Sidecar request failed", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    rbufsize = 0

    def log_message(self, *args):
        pass

    def log_error(self, *args):
        pass

    def reply(self, code: int, payload: dict):
        self.close_connection = True
        body = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def _trusted_local(self):
        port = self.server.server_port
        # Host gating rejects DNS rebinding; JSON-only POST and no CORS exclude browser cross-origin access.
        host = self.headers.get("Host")
        accepted = host in {f"127.0.0.1:{port}", f"localhost:{port}"}
        if not accepted or self.headers.get("Origin") is not None:
            self.reply(403, {"error": "loopback_only"})
            return False
        return True

    def do_GET(self):
        if not self._trusted_local():
            return
        if self.path != "/health":
            self.reply(404, {"error": "not_found"})
            return
        index = self.server.index
        self.reply(200, {"releaseVersion": index.version, "releaseChecksum": index.checksum, "partial": index.partial})

    def do_POST(self):
        if not self._trusted_local():
            return
        if self.path != "/search":
            self.reply(404, {"error": "not_found"})
            return
        try:
            if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding") is not None:
                raise ValueError()
            length = int(self.headers.get("Content-Length", ""))
            if not 1 <= length <= MAX_BODY_BYTES:
                raise ValueError()
            deadline = time.monotonic() + 3
            body = bytearray()
            while len(body) < length:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError()
                self.connection.settimeout(left)
                chunk = self.rfile.read(length - len(body))
                if not chunk:
                    raise ValueError()
                body.extend(chunk)
            self.connection.settimeout(3)
            x = json.loads(body)
            if not isinstance(x, dict) or set(x) != {"query", "releaseVersion", "releaseChecksum", "limit"}:
                raise ValueError()
            query, version, checksum, limit = x["query"], x["releaseVersion"], x["releaseChecksum"], x["limit"]
            if not isinstance(query, str) or not 0 < len(query.strip()) <= MAX_QUERY_CHARS or "\0" in query:
                raise ValueError()
            if not valid_version(version) or not valid_checksum(checksum) or type(limit) is not int or not 1 <= limit <= 100:
                raise ValueError()
        except (ValueError, UnicodeError, TimeoutError, OSError):
            self.reply(400, {"error": "invalid_request"})
            return
        index = self.server.index
        if version != index.version or not hmac.compare_digest(checksum, index.checksum):
            self.reply(409, {"error": "index_release_mismatch"})
            return
        try:
            started = time.monotonic()
            result = index.search(self.server.encoder.encode([query.strip()])[0], limit)
            if time.monotonic() - started > self.server.query_budget:
                self.reply(503, {"error": "query_budget_exceeded"})
                return
        except Exception:
            self.reply(503, {"error": "encoder_unavailable"})
            return
        self.reply(200, {"ids": result})


def bounded(lo, hi):
    def parse(value: str):
        n = int(value)
        if not lo <= n <= hi:
            raise argparse.ArgumentTypeError(f"must be between {lo} and {hi}")
        return n
    return parse


def build(args):
    # Validate input shape and release before loading a large model.
    db = None
    try:
        if args.json:
            if args.sample_per_category:
                raise TrialError("Category sampling only applies to the explicitly selected local SQLite corpus")
            version, checksum, rows = json_records(args.json, args.release_version, args.release_checksum, args.max_rows)
        else:
            if args.release_version or args.release_checksum:
                raise TrialError("SQLite mode uses release metadata already stored in the corpus")
            source = args.sqlite.resolve(strict=True)
            if not source.is_file():
                raise TrialError("SQLite source must be a local regular file")
            if Path(f"{source}-wal").exists():
                raise TrialError("Checkpoint or create a consistent offline copy of the SQLite database first")
            db = sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)
            db.execute("pragma query_only=on")
            db.execute("pragma trusted_schema=off")
            release_id, version, checksum = sqlite_release(db)
            count = db.execute("select count(*) from case_rag_casecorpusdocument where release_id=?", (release_id,)).fetchone()[0]
            if count < 1 or (count > args.max_rows and not args.sample_per_category):
                raise TrialError("Corpus release exceeds the row cap or is empty")
            rows = sqlite_records(db, release_id, args.max_rows, args.sample_per_category)
        started = time.monotonic()
        ids, vectors, skipped = encode_rows(DeepPulse(args.model_dir, args.threads), rows, args.batch_size)
        partial = bool(args.sample_per_category)
        write_index(args.output, ids, vectors, version, checksum, partial, args.replace)
        print(json.dumps({"indexed": len(ids), "skippedWithoutClinicalFields": skipped,
                          "sampled": partial, "elapsedSeconds": round(time.monotonic() - started, 2)}, separators=(",", ":")))
    finally:
        if db is not None:
            db.close()


def serve(args):
    index = DenseIndex(args.index)
    model = DeepPulse(args.model_dir, args.threads)
    with LoopbackServer(("127.0.0.1", args.port), Handler) as server:
        server.index, server.encoder, server.query_budget = index, model, args.query_budget
        scope = "sample only" if index.partial else "not sampled"
        print(f"DeepPulse local sidecar ready at 127.0.0.1:{server.server_port} ({len(index.ids)} indexed rows; {scope})", flush=True)
        server.serve_forever()


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    builder = actions.add_parser("build")
    starter = actions.add_parser("serve")
    for parser in (builder, starter):
        parser.add_argument("--model-dir", required=True, type=Path)
        parser.add_argument("--threads", type=bounded(1, 8), default=3)
    origin = builder.add_mutually_exclusive_group(required=True)
    origin.add_argument("--json", type=Path, help="synthetic-only JSON containing integer IDs and text")
    origin.add_argument("--sqlite", type=Path, help="explicit path to a checkpointed local corpus SQLite file")
    builder.add_argument("--release-version")
    builder.add_argument("--release-checksum")
    builder.add_argument("--output", required=True, type=Path)
    builder.add_argument("--replace", action="store_true")
    builder.add_argument("--max-rows", type=bounded(1, MAX_ROWS), default=MAX_ROWS)
    builder.add_argument("--sample-per-category", type=bounded(1, MAX_ROWS), help="SQLite-only partial index for a deterministic trial sample")
    builder.add_argument("--batch-size", type=bounded(1, 16), default=4)
    starter.add_argument("--index", required=True, type=Path)
    starter.add_argument("--port", type=bounded(1024, 65535), default=8097)
    starter.add_argument("--query-budget", type=bounded(1, 15), default=4, help="discard late responses; in-flight CPU inference runs to completion")
    args = cli.parse_args(argv)
    try:
        (build if args.action == "build" else serve)(args)
    except (TrialError, sqlite3.DatabaseError, OSError, ImportError, ValueError, zipfile.BadZipFile):
        # Never print source contents, ingestion paths, or dependency exception details.
        print("DeepPulse trial failed; verify the local dependencies, pinned model files, corpus/index, and port.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
