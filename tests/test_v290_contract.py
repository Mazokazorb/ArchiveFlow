import hashlib
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import archiveflow_upload.models as af_models
import archiveflow_upload.recovery as af_recovery
import archiveflow_upload.verification as af_verification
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
        self.access_key = "ak_secret_value"
        self.secret_key = "sk_secret_value"
        self.secure = True
        self._routes = {}

    def set_handler(self, method, fn):
        self._routes[method] = fn

    def _dispatch(self, method, url, **kw):
        return self._routes[method](url, **kw)

    def get(self, url, **kw):
        return self._dispatch("GET", url, **kw)

    def head(self, url, **kw):
        return self._dispatch("HEAD", url, **kw)

    def post(self, url, **kw):
        return self._dispatch("POST", url, **kw)

    def put(self, url, **kw):
        return self._dispatch("PUT", url, **kw)


class TestArchiveFlowV290Contract(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="af_v290_")
        self.state_dir = os.path.join(self.tmpdir, "upload_states")
        os.makedirs(self.state_dir, exist_ok=True)
        self.config_path = os.path.join(self.tmpdir, "ia.ini")
        with open(self.config_path, "w", encoding="utf-8") as fh:
            fh.write("[s3]\naccess = ak_secret_value\nsecret = sk_secret_value\n")

        self.fpath = os.path.join(self.tmpdir, "movie.mkv")
        self.payload = b"M" * (96 * 1024)
        with open(self.fpath, "wb") as fh:
            fh.write(self.payload)
        self.local_md5 = hashlib.md5(self.payload).hexdigest()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _base_multipart_handlers(self, sess, counts):
        sess.set_handler("POST", lambda u, **kw: (
            counts.__setitem__("init", counts["init"] + 1)
            or _FakeResp(200, "<InitiateMultipartUploadResult><UploadId>UID-244</UploadId></InitiateMultipartUploadResult>")
            if "?uploads" in u else (
                counts.__setitem__("complete", counts["complete"] + 1)
                or _FakeResp(200, '<CompleteMultipartUploadResult><ETag>"comp-244"</ETag></CompleteMultipartUploadResult>')
            )
        ))
        sess.set_handler("PUT", lambda u, **kw: (
            counts.__setitem__("put", counts["put"] + 1)
            or (kw["data"].read() and False)
            or _FakeResp(200, headers={"ETag": f'"e-{counts["put"]}"'})
        ))

    def test_scenario_a_delayed_propagation_head_404_then_verified(self):
        sess = _MockSession()
        counts = {"init": 0, "put": 0, "complete": 0, "head": 0, "meta": 0}
        self._base_multipart_handlers(sess, counts)

        def on_head(u, **kw):
            counts["head"] += 1
            if counts["head"] < 3:
                return _FakeResp(404, "Not Found")
            return _FakeResp(200, headers={"Content-Length": str(len(self.payload)), "ETag": '"comp-244"'})

        def on_get(u, **kw):
            if "?uploads" in u:
                return _FakeResp(200, "<ListMultipartUploadsResult></ListMultipartUploadsResult>")
            counts["meta"] += 1
            if counts["meta"] < 3:
                return _FakeResp(404, "Not indexed")
            return _FakeResp(200, json.dumps({
                "files": [{"name": "movie.mkv", "size": len(self.payload), "md5": self.local_md5}]
            }))

        sess.set_handler("HEAD", on_head)
        sess.set_handler("GET", on_get)

        events = []
        res = af_recovery.run_resumable_upload(
            config_path=self.config_path,
            job_id="cen_a",
            identifier="item-a",
            files_spec=[{"path": self.fpath, "remote_name": "movie.mkv"}],
            metadata={},
            queue_derive=False,
            cancel_event=threading.Event(),
            emit_cb=events.append,
            session=sess,
            state_dir=self.state_dir,
            multipart_threshold=32 * 1024,
            part_size=48 * 1024,
            verify_timeout_s=5.0,
            verify_initial_delay_s=0.01,
            verify_max_delay_s=0.02,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(counts["put"], 2)
        self.assertEqual(counts["complete"], 1)
        saved = af_models.load_job_state(res["state_path"])
        self.assertEqual(saved["files"][0]["verification_status"], af_models.STATE_VERIFIED)
        self.assertTrue(saved["files"][0]["multipart_completion_confirmed"])

    def test_scenario_b_suspicious_content_length_1_recovers_to_verified(self):
        sess = _MockSession()
        counts = {"init": 0, "put": 0, "complete": 0, "head": 0, "meta": 0}
        self._base_multipart_handlers(sess, counts)
        obs_events = []

        def on_head(u, **kw):
            counts["head"] += 1
            if counts["head"] == 1:
                return _FakeResp(200, headers={
                    "Content-Length": "1",
                    "Server": "IA-S3",
                    "Authorization": "LOW secret_should_not_log",
                })
            return _FakeResp(200, headers={"Content-Length": str(len(self.payload)), "ETag": '"comp-244"'})

        def on_get(u, **kw):
            if "?uploads" in u:
                return _FakeResp(200, "<ListMultipartUploadsResult></ListMultipartUploadsResult>")
            counts["meta"] += 1
            if counts["meta"] == 1:
                return _FakeResp(404)
            return _FakeResp(200, json.dumps({
                "files": [{"name": "movie.mkv", "size": len(self.payload), "md5": self.local_md5}]
            }))

        sess.set_handler("HEAD", on_head)
        sess.set_handler("GET", on_get)

        logs = []
        res = af_verification.verify_remote_file_integrity(
            session=sess,
            identifier="item-b",
            remote_name="movie.mkv",
            expected_size=len(self.payload),
            expected_md5=self.local_md5,
            cancel_event=threading.Event(),
            on_log=logs.append,
            verify_timeout_s=5.0,
            initial_delay_s=0.01,
            max_delay_s=0.02,
            state_dir=self.state_dir,
            on_event=obs_events.append,
            job_id="cen_b",
        )
        self.assertTrue(res["verified"])
        ev_names = [e["event"] for e in obs_events]
        self.assertIn(af_models.EVENT_VERIFICATION_SUSPICIOUS_LENGTH, ev_names)
        self.assertIn(af_models.EVENT_VERIFICATION_RECOVERED, ev_names)
        # Garante que credenciais nunca aparecem nos logs
        joined = "\n".join(logs)
        self.assertNotIn("secret_should_not_log", joined)
        self.assertNotIn("sk_secret_value", joined)

    def test_scenario_c_metadata_confirms_while_head_returns_404(self):
        sess = _MockSession()
        sess.set_handler("HEAD", lambda u, **kw: _FakeResp(404))
        sess.set_handler("GET", lambda u, **kw: _FakeResp(200, json.dumps({
            "files": [{"name": "movie.mkv", "size": len(self.payload), "md5": self.local_md5}]
        })))
        res = af_verification.verify_remote_file_integrity(
            session=sess,
            identifier="item-c",
            remote_name="movie.mkv",
            expected_size=len(self.payload),
            expected_md5=self.local_md5,
            cancel_event=threading.Event(),
            on_log=lambda m: None,
            verify_timeout_s=2.0,
            state_dir=self.state_dir,
        )
        self.assertTrue(res["verified"])
        self.assertEqual(res["method"], "metadata_api")

    def test_scenario_d_real_mismatch_confirmed_by_both_head_and_metadata(self):
        sess = _MockSession()
        sess.set_handler("HEAD", lambda u, **kw: _FakeResp(200, headers={"Content-Length": "12345"}))
        sess.set_handler("GET", lambda u, **kw: _FakeResp(200, json.dumps({
            "files": [{"name": "movie.mkv", "size": 12345, "md5": "00000000000000000000000000000000"}]
        })))
        with self.assertRaises(af_models.IntegrityVerificationError):
            af_verification.verify_remote_file_integrity(
                session=sess,
                identifier="item-d",
                remote_name="movie.mkv",
                expected_size=len(self.payload),
                expected_md5=self.local_md5,
                cancel_event=threading.Event(),
                on_log=lambda m: None,
                verify_timeout_s=2.0,
                state_dir=self.state_dir,
            )

    def test_scenario_e_app_restart_during_verification_resumes_without_reupload(self):
        s_path = af_models.state_file_path(self.state_dir, "cen_e")
        af_models.save_job_state_atomic(s_path, {
            "job_id": "cen_e",
            "identifier": "item-e",
            "metadata": {},
            "queue_derive": False,
            "multipart_threshold": 32 * 1024,
            "part_size": 48 * 1024,
            "job_status": af_models.STATE_PENDING_VERIFICATION,
            "files": [{
                "identifier": "item-e",
                "object_key": "movie.mkv",
                "local_file_path": self.fpath,
                "local_file_size": len(self.payload),
                "local_md5": self.local_md5,
                "mode": "multipart",
                "upload_id": "UID-E",
                "completed_parts": {"1": {"etag": "e1", "size": 49152}, "2": {"etag": "e2", "size": 49152}},
                "multipart_completion_confirmed": True,
                "verification_status": af_models.STATE_PENDING_VERIFICATION,
                "state": af_models.STATE_PENDING_VERIFICATION,
            }],
        })

        pending = json.loads(ia_bridge.list_pending_resumable_jobs(self.config_path))["jobs"]
        self.assertIn("cen_e", pending)

        sess = _MockSession()
        counts = {"init": 0, "put": 0, "complete": 0}
        self._base_multipart_handlers(sess, counts)
        sess.set_handler("HEAD", lambda u, **kw: _FakeResp(404))
        sess.set_handler("GET", lambda u, **kw: _FakeResp(200, json.dumps({
            "files": [{"name": "movie.mkv", "size": len(self.payload), "md5": self.local_md5}]
        })))

        res = af_recovery.run_resumable_upload(
            config_path=self.config_path,
            job_id="cen_e",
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
        )
        self.assertTrue(res["ok"])
        self.assertEqual(counts["init"], 0)
        self.assertEqual(counts["put"], 0)
        self.assertEqual(counts["complete"], 0)

    def test_scenario_f_network_500_or_timeout_defers_without_failed(self):
        sess = _MockSession()
        sess.set_handler("HEAD", lambda u, **kw: _FakeResp(500, "Internal Error"))
        sess.set_handler("GET", lambda u, **kw: (_ for _ in ()).throw(TimeoutError("timed out")))

        with self.assertRaises(af_models.RecoveryRequiredError) as ctx:
            af_verification.verify_remote_file_integrity(
                session=sess,
                identifier="item-f",
                remote_name="movie.mkv",
                expected_size=len(self.payload),
                expected_md5=self.local_md5,
                cancel_event=threading.Event(),
                on_log=lambda m: None,
                verify_timeout_s=0.05,
                initial_delay_s=0.01,
                max_delay_s=0.02,
                state_dir=self.state_dir,
            )
        self.assertEqual(ctx.exception.verification_status, af_models.STATE_PENDING_VERIFICATION)

    def test_scenario_g_ambiguous_complete_multipart_reconciles_remotely(self):
        s_path = af_models.state_file_path(self.state_dir, "cen_g")
        af_models.save_job_state_atomic(s_path, {
            "job_id": "cen_g",
            "identifier": "item-g",
            "metadata": {},
            "queue_derive": False,
            "multipart_threshold": 32 * 1024,
            "part_size": 48 * 1024,
            "job_status": "ACTIVE",
            "files": [{
                "identifier": "item-g",
                "object_key": "movie.mkv",
                "local_file_path": self.fpath,
                "local_file_size": len(self.payload),
                "local_md5": self.local_md5,
                "mode": "multipart",
                "upload_id": "UID-G",
                "completed_parts": {"1": {"etag": "e1", "size": 49152}, "2": {"etag": "e2", "size": 49152}},
                "consolidation_dispatched": True,
                "multipart_completion_confirmed": False,
                "verification_status": af_models.STATE_PENDING,
                "state": af_models.STATE_FINALIZING,
            }],
        })

        sess = _MockSession()
        counts = {"put": 0, "post": 0}
        sess.set_handler("PUT", lambda u, **kw: counts.__setitem__("put", counts["put"] + 1) or _FakeResp(200))
        sess.set_handler("POST", lambda u, **kw: (
            counts.__setitem__("post", counts["post"] + 1)
            or _FakeResp(404, "<Error><Code>NoSuchUpload</Code><Message>Already finalized</Message></Error>")
        ))
        sess.set_handler("HEAD", lambda u, **kw: _FakeResp(404))
        sess.set_handler("GET", lambda u, **kw: _FakeResp(200, json.dumps({
            "files": [{"name": "movie.mkv", "size": len(self.payload), "md5": self.local_md5}]
        })))

        res = af_recovery.run_resumable_upload(
            config_path=self.config_path,
            job_id="cen_g",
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
        )
        self.assertTrue(res["ok"])
        self.assertEqual(counts["put"], 0)
        self.assertEqual(counts["post"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
