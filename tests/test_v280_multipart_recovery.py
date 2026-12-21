import hashlib
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import archiveflow_upload.models as af_models
import archiveflow_upload.transport as af_transport
import archiveflow_upload.verification as af_verification
import archiveflow_upload.recovery as af_recovery
import ia_bridge


class _FakeResp:
    def __init__(self, status_code=200, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}

    def json(self):
        return json.loads(self.text)


class _MockSession:
    def __init__(self):
        self.protocol = "https:"
        self.host = "archive.org"
        self.s3_host = "s3.us.archive.org"
        self.access_key = "ak"
        self.secret_key = "sk"
        self.secure = True
        self.calls = []
        self._routes = {}

    def set_handler(self, method, handler):
        self._routes[method] = handler

    def _handle(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if method not in self._routes:
            raise AssertionError(f"Unexpected {method} {url}")
        return self._routes[method](url, **kwargs)

    def get(self, url, **kwargs):
        return self._handle("GET", url, **kwargs)

    def head(self, url, **kwargs):
        return self._handle("HEAD", url, **kwargs)

    def post(self, url, **kwargs):
        return self._handle("POST", url, **kwargs)

    def put(self, url, **kwargs):
        return self._handle("PUT", url, **kwargs)

    def delete(self, url, **kwargs):
        return self._handle("DELETE", url, **kwargs)


class TestArchiveFlowV280MultipartRecovery(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="af_v280_")
        self.state_dir = os.path.join(self.tmpdir, "upload_states")
        os.makedirs(self.state_dir, exist_ok=True)
        self.config_path = os.path.join(self.tmpdir, "ia.ini")
        with open(self.config_path, "w", encoding="utf-8") as fh:
            fh.write("[s3]\naccess = ak\nsecret = sk\n")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_01_endpoint_consistency_complete_vs_head_object(self):
        sess = _MockSession()
        fname = "Fleabag 2 [Mazokazorb Collection].mkv"
        ident = "fleabag-mazokazorb_collection"
        complete_url = af_transport.build_s3_url(sess, ident, fname, action="complete", upload_id="UID-1")
        head_url = af_transport.build_s3_url(sess, ident, fname, action="object")
        self.assertEqual(complete_url.split("?")[0], head_url)
        self.assertIn("s3.us.archive.org/fleabag-mazokazorb_collection/Fleabag%202%20%5BMazokazorb%20Collection%5D.mkv", head_url)

    def test_02_http_404_backoff_and_metadata_api_recovery(self):
        sess = _MockSession()
        expected_md5 = "d41d8cd98f00b204e9800998ecf8427e"
        expected_size = 838850000
        fname = "Fleabag 2 [Mazokazorb Collection].mkv"

        meta_calls = {"n": 0}
        head_calls = {"n": 0}
        stages = []
        logs = []

        def on_get(url, **kw):
            meta_calls["n"] += 1
            if meta_calls["n"] < 3:
                return _FakeResp(404, "Not indexed yet")
            return _FakeResp(200, json.dumps({
                "result": [{"name": fname, "size": expected_size, "md5": expected_md5}]
            }))

        def on_head(url, **kw):
            head_calls["n"] += 1
            return _FakeResp(404, "Not Found")

        sess.set_handler("GET", on_get)
        sess.set_handler("HEAD", on_head)

        res = af_verification.verify_remote_file_integrity(
            session=sess,
            identifier="fleabag-mazokazorb_collection",
            remote_name=fname,
            expected_size=expected_size,
            expected_md5=expected_md5,
            cancel_event=threading.Event(),
            on_log=logs.append,
            verify_timeout_s=5.0,
            initial_delay_s=0.02,
            max_delay_s=0.05,
            state_dir=self.state_dir,
            on_stage_change=lambda st, msg: stages.append(st),
            is_multipart=True,
        )

        self.assertTrue(res["verified"])
        self.assertEqual(res["method"], "metadata_api")
        self.assertEqual(meta_calls["n"], 3)
        self.assertEqual(head_calls["n"], 3)
        self.assertIn(af_models.STATE_PENDING_VERIFICATION, stages)
        self.assertTrue(any("HTTP 404" in l for l in logs))

    def test_03_multipart_etag_never_accepted_as_final_md5_proof(self):
        sess = _MockSession()
        expected_md5 = "0123456789abcdef0123456789abcdef"
        expected_size = 50000000
        fname = "movie.mkv"

        meta_calls = {"n": 0}

        def on_get(url, **kw):
            meta_calls["n"] += 1
            # Attempt 1: Metadata API returns size only (no md5 yet)
            if meta_calls["n"] == 1:
                return _FakeResp(200, json.dumps({"result": [{"name": fname, "size": expected_size}]}))
            # Attempt 2: Metadata API returns real MD5
            return _FakeResp(200, json.dumps({"result": [{"name": fname, "size": expected_size, "md5": expected_md5}]}))

        def on_head(url, **kw):
            # HeadObject returns 200 with multipart composite ETag (-105)
            return _FakeResp(200, "", headers={"Content-Length": str(expected_size), "ETag": '"abcdefabcdefabcdefabcdefabcdefab-105"'})

        sess.set_handler("GET", on_get)
        sess.set_handler("HEAD", on_head)

        res = af_verification.verify_remote_file_integrity(
            session=sess,
            identifier="test-item",
            remote_name=fname,
            expected_size=expected_size,
            expected_md5=expected_md5,
            cancel_event=threading.Event(),
            on_log=lambda m: None,
            verify_timeout_s=5.0,
            initial_delay_s=0.01,
            max_delay_s=0.02,
            state_dir=self.state_dir,
            is_multipart=True,
        )
        self.assertTrue(res["verified"])
        self.assertEqual(res["method"], "metadata_api")
        self.assertEqual(meta_calls["n"], 2)

    def test_04_integrity_mismatch_raises_and_never_masks_as_success(self):
        sess = _MockSession()
        sess.set_handler("GET", lambda u, **kw: _FakeResp(200, json.dumps({
            "result": [{"name": "a.mkv", "size": 100, "md5": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}]
        })))
        with self.assertRaises(af_models.IntegrityVerificationError):
            af_verification.verify_remote_file_integrity(
                session=sess,
                identifier="test-item",
                remote_name="a.mkv",
                expected_size=100,
                expected_md5="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                cancel_event=threading.Event(),
                on_log=lambda m: None,
                verify_timeout_s=1.0,
                state_dir=self.state_dir,
            )

    def test_05_http_403_429_5xx_specific_handling(self):
        logs = []
        cancel_ev = threading.Event()
        ctrl = af_transport.CongestionController()

        # 403 -> immediate failure, no retries
        calls_403 = {"n": 0}
        def fn_403():
            calls_403["n"] += 1
            return _FakeResp(403, "<Error><Code>AccessDenied</Code><Message>Forbidden</Message></Error>")

        with self.assertRaises(af_models.UploadProtocolError) as ctx:
            af_transport.execute_with_retry(
                "Test403", fn_403, cancel_ev, logs.append,
                max_retries=3, state_dir=self.state_dir, congestion_ctrl=ctrl,
                endpoint="https://s3.us.archive.org/x/y", identifier="x", stage="UPLOADING",
            )
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(calls_403["n"], 1)

        # 429 -> respects Retry-After and recovers
        calls_429 = {"n": 0}
        def fn_429():
            calls_429["n"] += 1
            if calls_429["n"] == 1:
                return _FakeResp(429, "Too Many Requests", headers={"Retry-After": "0.02"})
            return _FakeResp(200, "OK")

        with mock.patch("archiveflow_upload.transport.random.uniform", return_value=0.01):
            r429 = af_transport.execute_with_retry(
                "Test429", fn_429, cancel_ev, logs.append,
                max_retries=2, state_dir=self.state_dir, congestion_ctrl=ctrl,
                endpoint="https://s3.us.archive.org/x/y", identifier="x", stage="UPLOADING",
            )
        self.assertEqual(r429.status_code, 200)
        self.assertEqual(calls_429["n"], 2)

        # 502 -> retries and recovers
        calls_5xx = {"n": 0}
        def fn_5xx():
            calls_5xx["n"] += 1
            if calls_5xx["n"] == 1:
                return _FakeResp(502, "Bad Gateway")
            return _FakeResp(200, "OK")

        with mock.patch("archiveflow_upload.transport.sleep_with_cancel", return_value=None):
            r5xx = af_transport.execute_with_retry(
                "Test5xx", fn_5xx, cancel_ev, logs.append,
                max_retries=2, state_dir=self.state_dir, congestion_ctrl=ctrl,
                endpoint="https://s3.us.archive.org/x/y", identifier="x", stage="FINALIZING",
            )
        self.assertEqual(r5xx.status_code, 200)
        self.assertEqual(calls_5xx["n"], 2)

    def test_06_recovery_required_never_reuploads_consolidated_file(self):
        fpath = os.path.join(self.tmpdir, "Fleabag 2 [Mazokazorb Collection].mkv")
        payload = b"X" * (96 * 1024)
        with open(fpath, "wb") as fh:
            fh.write(payload)
        local_md5 = hashlib.md5(payload).hexdigest()

        sess = _MockSession()
        counts = {"init": 0, "put_part": 0, "complete": 0, "meta_get": 0}
        meta_ready = {"ok": False}

        def on_get(url, **kw):
            if "?uploads" in url:
                return _FakeResp(200, "<ListMultipartUploadsResult></ListMultipartUploadsResult>")
            counts["meta_get"] += 1
            if not meta_ready["ok"]:
                return _FakeResp(404, "Not indexed yet")
            return _FakeResp(200, json.dumps({
                "result": [{"name": "Fleabag 2 [Mazokazorb Collection].mkv", "size": len(payload), "md5": local_md5}]
            }))

        def on_head(url, **kw):
            return _FakeResp(404, "Not Found")

        def on_post(url, **kw):
            if "?uploads" in url:
                counts["init"] += 1
                return _FakeResp(200, "<InitiateMultipartUploadResult><UploadId>UID-838</UploadId></InitiateMultipartUploadResult>")
            if "uploadId=UID-838" in url:
                counts["complete"] += 1
                return _FakeResp(200, '<CompleteMultipartUploadResult><ETag>"comp-2"</ETag></CompleteMultipartUploadResult>')
            return _FakeResp(404)

        def on_put(url, **kw):
            counts["put_part"] += 1
            data = kw["data"].read()
            return _FakeResp(200, headers={"ETag": f'"etag-{counts["put_part"]}"'})

        sess.set_handler("GET", on_get)
        sess.set_handler("HEAD", on_head)
        sess.set_handler("POST", on_post)
        sess.set_handler("PUT", on_put)

        events1 = []
        # 1) First run: upload 2 parts + consolidate, then verification times out -> RECOVERY_REQUIRED
        with self.assertRaises(af_models.RecoveryRequiredError):
            af_recovery.run_resumable_upload(
                config_path=self.config_path,
                job_id="job_838mb",
                identifier="fleabag-mazokazorb_collection",
                files_spec=[{"path": fpath, "remote_name": "Fleabag 2 [Mazokazorb Collection].mkv"}],
                metadata={},
                queue_derive=False,
                cancel_event=threading.Event(),
                emit_cb=events1.append,
                session=sess,
                state_dir=self.state_dir,
                multipart_threshold=32 * 1024,
                part_size=48 * 1024,
                verify_timeout_s=0.05,
                verify_initial_delay_s=0.01,
                verify_max_delay_s=0.02,
            )

        self.assertEqual(counts["init"], 1)
        self.assertEqual(counts["put_part"], 2)
        self.assertEqual(counts["complete"], 1)

        # Verify persisted state has RECOVERY_REQUIRED & consolidation_completed=True & parts intact
        s_path = af_models.state_file_path(self.state_dir, "job_838mb")
        saved = af_models.load_job_state(s_path)
        self.assertEqual(saved["job_status"], af_models.STATE_RECOVERY_REQUIRED)
        self.assertTrue(saved["files"][0]["consolidation_completed"])
        self.assertEqual(len(saved["files"][0]["completed_parts"]), 2)

        # Verify list_pending_resumable_jobs finds RECOVERY_REQUIRED after app restart
        pending = json.loads(ia_bridge.list_pending_resumable_jobs(self.config_path))["jobs"]
        self.assertIn("job_838mb", pending)

        # 2) Resume after app restart once Metadata API is ready: ZERO re-uploads, ZERO re-consolidation!
        meta_ready["ok"] = True
        events2 = []
        res = af_recovery.run_resumable_upload(
            config_path=self.config_path,
            job_id="job_838mb",
            identifier="",
            files_spec=[],
            metadata={},
            queue_derive=False,
            cancel_event=threading.Event(),
            emit_cb=events2.append,
            session=sess,
            state_dir=self.state_dir,
            is_resume=True,
            verify_timeout_s=2.0,
            verify_initial_delay_s=0.01,
            verify_max_delay_s=0.02,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(counts["init"], 1)
        self.assertEqual(counts["put_part"], 2)
        self.assertEqual(counts["complete"], 1)
        saved2 = af_models.load_job_state(s_path)
        self.assertEqual(saved2["job_status"], af_models.STATE_COMPLETED)
        self.assertEqual(saved2["files"][0]["state"], af_models.STATE_VERIFIED)

    def test_07_interruption_during_finalizing_handles_nosuchupload_safely(self):
        fpath = os.path.join(self.tmpdir, "video.mkv")
        payload = b"Z" * (64 * 1024)
        with open(fpath, "wb") as fh:
            fh.write(payload)
        local_md5 = hashlib.md5(payload).hexdigest()

        # Simulate state interrupted in FINALIZING (consolidation_dispatched=True, consolidation_completed=False)
        s_path = af_models.state_file_path(self.state_dir, "job_fin")
        af_models.save_job_state_atomic(s_path, {
            "job_id": "job_fin",
            "identifier": "fin-item",
            "metadata": {},
            "queue_derive": False,
            "multipart_threshold": 32 * 1024,
            "part_size": 32 * 1024,
            "job_status": "ACTIVE",
            "files": [{
                "path": fpath,
                "name": "video.mkv",
                "size": len(payload),
                "md5": local_md5,
                "content_md5_b64": "",
                "mode": "multipart",
                "upload_id": "UID-FIN",
                "completed_parts": {"1": {"etag": "e1", "size": 32768}, "2": {"etag": "e2", "size": 32768}},
                "consolidation_dispatched": True,
                "consolidation_completed": False,
                "server_confirmed": False,
                "state": af_models.STATE_FINALIZING,
            }],
        })

        sess = _MockSession()
        counts = {"put": 0, "post": 0}
        sess.set_handler("POST", lambda u, **kw: (
            counts.__setitem__("post", counts["post"] + 1)
            or _FakeResp(404, "<Error><Code>NoSuchUpload</Code><Message>Already finalized</Message></Error>")
        ))
        sess.set_handler("HEAD", lambda u, **kw: _FakeResp(404))
        sess.set_handler("GET", lambda u, **kw: _FakeResp(200, json.dumps({
            "result": [{"name": "video.mkv", "size": len(payload), "md5": local_md5}]
        })))
        sess.set_handler("PUT", lambda u, **kw: counts.__setitem__("put", counts["put"] + 1) or _FakeResp(200))

        res = af_recovery.run_resumable_upload(
            config_path=self.config_path,
            job_id="job_fin",
            identifier="",
            files_spec=[],
            metadata={},
            queue_derive=False,
            cancel_event=threading.Event(),
            emit_cb=lambda e: None,
            session=sess,
            state_dir=self.state_dir,
            is_resume=True,
            verify_timeout_s=2.0,
            verify_initial_delay_s=0.01,
            verify_max_delay_s=0.02,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(counts["put"], 0)
        self.assertEqual(counts["post"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
