"""Fast synthetic tests for the optional sidecar, requiring only NumPy."""
import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

import numpy as np

from deeppulse_trial import (
    DenseIndex, Handler, LoopbackServer, TrialError,
    json_records, sqlite_records, sqlite_release, write_index,
)


class TrialTests(unittest.TestCase):
    version = "synthetic-v1"
    checksum = hashlib.sha256(b"synthetic").hexdigest()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "index.npz"
        self.vectors = np.zeros((3, 1024), dtype=np.float32)
        self.vectors[0, 1] = self.vectors[1, 0] = self.vectors[2, 0] = 1

    def make_index(self, partial=False):
        write_index(self.path, np.asarray([3, 2, 1], dtype=np.int64), self.vectors,
                    self.version, self.checksum, partial, False)
        return DenseIndex(self.path)

    def test_index_round_trip_private_and_stable_ties(self):
        index = self.make_index(True)
        self.assertTrue(index.partial)
        self.assertEqual(index.search(self.vectors[1], 2), [1, 2])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(b"synthetic clinical text", self.path.read_bytes())
        with self.assertRaises(TrialError):
            self.make_index()
        self.path.chmod(0o644)
        with self.assertRaises(TrialError):
            DenseIndex(self.path)

    def test_sqlite_read_projection_and_partial_selection(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            create table case_rag_ragcorpusrelease
                (id integer, version text, checksum_sha256 text, is_active integer,
                corpus_slug text, created_at text);
            create table case_rag_casecorpusdocument
                (id integer primary key, category text, structured_data text, release_id integer);
        """)
        db.execute("insert into case_rag_ragcorpusrelease values(1,?,?,1,'curated-tcm-cases','2026-12-13')",
                   (self.version, self.checksum))
        for i, cat in ((1, "pulmonary"), (2, "pulmonary"), (3, "stomach"), (4, "stomach")):
            text = json.dumps({"主诉": "干咳、咯痰", "姓名": "SYNTHETIC NAME", "按语点评": "SYNTHETIC COMMENT"})
            db.execute("insert into case_rag_casecorpusdocument values(?,?,?,1)", (i, cat, text))
        self.assertEqual(sqlite_release(db), (1, self.version, self.checksum))
        parts = list(sqlite_records(db, 1, 8, 1))
        self.assertEqual(len(parts), 2)
        self.assertTrue(all("主诉：干咳、咯痰" in text for _, text in parts))
        self.assertTrue(all("SYNTHETIC" not in text for _, text in parts))
        self.assertEqual(len(list(sqlite_records(db, 1, 4, None))), 4)
        with self.assertRaises(TrialError):
            list(sqlite_records(db, 1, 3, None))

    def test_json_requires_synthetic_metadata_and_integer_ids(self):
        source = Path(self.tmp.name) / "source.json"
        source.write_text('{"documents":[{"id":1,"text":"测试"}]}', encoding="utf-8")
        _, _, rows = json_records(source, self.version, self.checksum, 1)
        self.assertEqual(list(rows), [(1, "测试")])
        with self.assertRaises(TrialError):
            json_records(source, self.version, "wrong", 1)
        source.write_text('{"documents":[{"id":true,"text":"测试"}]}', encoding="utf-8")
        _, _, rows = json_records(source, self.version, self.checksum, 1)
        with self.assertRaises(TrialError):
            list(rows)

    def test_http_ids_only_verify_release_and_reject_cross_origin(self):
        index = self.make_index()
        with LoopbackServer(("127.0.0.1", 0), Handler) as server:
            server.index, server.query_budget = index, 3
            requests = []
            vectors = self.vectors

            class Fake:
                def encode(_, texts):
                    requests.extend(texts)
                    return vectors[1:2]

            server.encoder = Fake()
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                body = {"query": "合成", "releaseVersion": self.version, "releaseChecksum": self.checksum, "limit": 2}
                def send(url, payload=None, headers=None):
                    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    try:
                        conn.request("GET" if payload is None else "POST", url, None if payload is None else json.dumps(payload),
                                     {"Content-Type": "application/json", **(headers or {})})
                        r = conn.getresponse()
                        return r.status, json.loads(r.read())
                    finally:
                        conn.close()

                self.assertEqual(send("/health"), (200, {"releaseVersion": self.version, "releaseChecksum": self.checksum, "partial": False}))
                self.assertEqual(send("/search", body), (200, {"ids": [1, 2]}))
                self.assertEqual(send("/search", {**body, "releaseVersion": "stale"})[0], 409)
                self.assertEqual(send("/search", {**body, "limit": 101})[0], 400)
                self.assertEqual(send("/search", body, {"Host": "fake.invalid:8097"})[0], 403)
                self.assertEqual(send("/search", body, {"Origin": "https://fake.invalid"})[0], 403)
                self.assertEqual(requests, ["合成"])
            finally:
                server.shutdown()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
