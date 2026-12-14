"""Offline integration checks. No test contacts a transcription provider."""
import copy
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app import api_key, create_app
from transcriber.audio import MAX_BYTES, MAX_SECONDS, prepare
from transcriber.jobs import Jobs
from transcriber.sarvam import SarvamRunner
from transcriber.storage import Store, atomic_json, normalise_segments

HEADERS = {"X-Interview-Client": "local-ui"}
RAW = {"transcript": "Hello. Hmm. Marks kaise record hote hain?",
       "diarized_transcript": {"entries": [
           {"start_time_seconds": 0, "end_time_seconds": .7, "speaker_id": "1", "transcript": "Hello."},
           {"start_time_seconds": .3, "end_time_seconds": .5, "speaker_id": "0", "transcript": "Hmm."},
           {"start_time_seconds": .7, "end_time_seconds": 1.8, "speaker_id": "0", "transcript": "Marks kaise record hote hain?"}]}}


def wav_bytes(seconds=2):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
        wav.writeframes(b"\0\0" * int(seconds * 16000))
    return stream.getvalue()


def write_silent_wav(path, seconds):
    block = b"\0\0" * 16000
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
        for _ in range(seconds):
            wav.writeframesraw(block)


class AudioLengthTests(unittest.TestCase):
    def test_35_minute_file_is_prepared_and_longer_file_is_rejected(self):
        self.assertEqual(MAX_SECONDS, 35 * 60)
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / "source.wav", Path(directory) / "prepared.wav"
            write_silent_wav(source, MAX_SECONDS)
            self.assertLess(source.stat().st_size, MAX_BYTES)
            self.assertEqual(prepare(source, target)["duration_seconds"], MAX_SECONDS)
            write_silent_wav(source, MAX_SECONDS + 1)
            with self.assertRaisesRegex(ValueError, "no longer than 35 minutes"):
                prepare(source, target)


class ConfigurationTests(unittest.TestCase):
    def test_local_env_key_and_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text('SARVAM_API_KEY="quoted#test" # local only\n', encoding="utf-8")
            (root / "local_config.py").write_text('SARVAM_API_KEY = "fallback"\n', encoding="utf-8")
            with patch("app.ROOT", root), patch.dict(os.environ, {}, clear=True):
                self.assertEqual(api_key(), "quoted#test")
                os.environ["SARVAM_API_KEY"] = "process-key"
                self.assertEqual(api_key(), "process-key")
                os.environ["SARVAM_API_KEY"] = ""
                self.assertEqual(api_key(), "")
                del os.environ["SARVAM_API_KEY"]
                (root / ".env").unlink()
                self.assertEqual(api_key(), "fallback")

    def test_bad_local_env_quoting_has_clear_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text('SARVAM_API_KEY="unfinished\n', encoding="utf-8")
            with patch("app.ROOT", root), patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "quoting in .env"):
                    api_key()


def draft(d):
    return {k: copy.deepcopy(d[k]) for k in ("revision", "title", "notes", "roles", "segments")}


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runner = Mock()
        self.app = create_app(Path(self.temp.name) / "interviews", key="offline-test-key-not-real", runner=self.runner)
        self.client = TestClient(self.app, headers=HEADERS)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def create(self, *, audio=True, transcript=True, title="Faculty interview 01"):
        files = {}
        if audio:
            files["audio"] = ("interview.wav", wav_bytes(), "audio/wav")
        if transcript:
            files["transcript"] = ("transcript.json", json.dumps(RAW).encode(), "application/json")
        response = self.client.post("/api/interviews", data={"title": title}, files=files)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_status_advertises_button_only_submission(self):
        status = self.client.get("/api/status").json()
        self.assertEqual(status["submission_contract"], "button_only")
        self.assertTrue(status["key_configured"])

    def test_upload_import_overlap_edit_restart_review_and_exports(self):
        d = self.create()
        self.assertEqual(d["audio"]["duration_seconds"], 2)
        self.assertTrue(d["audio"]["full_recording"])
        self.assertEqual([s["speaker"] for s in d["segments"]], ["A", "B", "B"])
        original = copy.deepcopy(d["original_segments"])
        body = draft(d); body["segments"][0]["text"] = "Corrected text."
        body["segments"][0]["speaker"] = "B"; body["segments"][1]["overlap"] = True
        body["roles"] = {"A": "Faculty", "B": "Interviewer"}
        saved = self.client.put(f'/api/interviews/{d["id"]}', json=body).json()
        self.assertEqual(saved["revision"], 2)
        self.assertEqual(saved["original_segments"], original)
        self.assertTrue((self.app.state.store.folder(d["id"]) / "previous-draft.json").exists())
        reopened = Store(self.app.state.store.root).load(d["id"])
        self.assertEqual(reopened["segments"][0]["text"], "Corrected text.")
        reviewed = self.client.post(f'/api/interviews/{d["id"]}/review', json={"revision":2}).json()
        self.assertEqual(reviewed["review_status"], "reviewed")
        edit = draft(reviewed); edit["notes"] = "Another edit"
        edited = self.client.put(f'/api/interviews/{d["id"]}', json=edit).json()
        self.assertEqual(edited["review_status"], "draft")
        for kind in ("json", "md", "txt"):
            response = self.client.get(f'/api/interviews/{d["id"]}/export?format={kind}')
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("offline-test-key", response.text)
            self.assertIn("Corrected text.", response.text)
            if kind != "json": self.assertIn("DRAFT", response.text)
        reviewed_export = self.client.get(f'/api/interviews/{d["id"]}/export?format=json&version=reviewed').json()
        self.assertEqual(reviewed_export["revision"], 2)
        self.assertEqual(reviewed_export["notes"], "")
        self.runner.run.assert_not_called()

    def test_same_revision_noop_and_stale_tab_conflict(self):
        d = self.create()
        same = self.client.put(f'/api/interviews/{d["id"]}', json=draft(d)).json()
        self.assertEqual(same["revision"], d["revision"])
        body = draft(d); body["title"] = "Changed title"
        self.assertEqual(self.client.put(f'/api/interviews/{d["id"]}', json=body).status_code, 200)
        self.assertEqual(self.client.put(f'/api/interviews/{d["id"]}', json=body).status_code, 409)

    def test_imported_audio_transcript_pair_is_not_trusted_as_cloud_cache(self):
        imported = self.create()
        self.assertEqual(imported["job"]["origin"], "imported")
        uploaded = self.create(transcript=False)
        stored = self.app.state.store.load(imported["id"])
        stored["model"] = copy.deepcopy(uploaded["model"])
        self.app.state.store.write(stored)
        self.runner.run.return_value = RAW
        r = self.client.post(f'/api/interviews/{uploaded["id"]}/transcribe',json={})
        self.assertEqual(r.status_code,200,r.text)
        self.app.state.jobs.futures[uploaded["id"]].result(timeout=5)
        self.runner.run.assert_called_once()
        self.assertEqual(self.app.state.store.load(uploaded["id"])["job"]["origin"], "sarvam_live")

    def test_invalid_audio_and_invalid_transcript_leave_no_partial_interview(self):
        for filename, content in [("fake.mp3", b"not audio"), ("file.exe", b"not audio")]:
            r = self.client.post("/api/interviews", files={"audio":(filename,content)})
            self.assertEqual(r.status_code,400)
        r = self.client.post("/api/interviews", files={"transcript":("bad.json",b'{"nonsense":true}')})
        self.assertEqual(r.status_code,400)
        self.assertEqual(self.client.get("/api/interviews").json(),[])

    def test_submission_without_checkbox_starts_transcription(self):
        self.runner.run.return_value = RAW
        d = self.create(transcript=False)
        r = self.client.post(f'/api/interviews/{d["id"]}/transcribe',json={})
        self.assertEqual(r.status_code,200,r.text)
        self.app.state.jobs.futures[d["id"]].result(timeout=5)
        self.runner.run.assert_called_once()

    def test_missing_key_prevents_cloud_request(self):
        self.app.state.jobs.key = ""
        d = self.create(transcript=False)
        r = self.client.post(f'/api/interviews/{d["id"]}/transcribe', json={})
        self.assertEqual(r.status_code, 400)
        self.runner.run.assert_not_called()

    def test_deleting_every_draft_row_does_not_trigger_retranscription(self):
        d = self.create()
        body = draft(d); body["segments"] = []
        self.assertEqual(self.client.put(f'/api/interviews/{d["id"]}',json=body).status_code,200)
        r = self.client.post(f'/api/interviews/{d["id"]}/transcribe',json={})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()["segments"],[])
        self.assertEqual(len(r.json()["original_segments"]),3)
        self.runner.run.assert_not_called()

    def test_malformed_json_shapes_are_rejected_without_server_errors(self):
        for raw in ([7], {"segments":[7]}, {"schema_version":1,"segments":[],"roles":7}):
            r = self.client.post("/api/interviews",files={"transcript":("bad.json",json.dumps(raw).encode())})
            self.assertEqual(r.status_code,400,r.text)

    def test_cross_origin_missing_header_and_path_traversal_rejected(self):
        r = self.client.post("/api/interviews",headers={"X-Interview-Client":""})
        self.assertEqual(r.status_code,403)
        r = self.client.post("/api/interviews",headers={"Origin":"https://other.example"})
        self.assertEqual(r.status_code,403)
        self.assertEqual(self.client.get("/api/interviews/not-a-uuid").status_code,404)
        self.assertEqual(self.client.get("/",headers={"Host":"other.example"}).status_code,400)

    def test_json_reimport_preserves_corrections_flags_and_originals(self):
        d = self.create(audio=False)
        body=draft(d);body["segments"][0]["text"]="Corrected";body["segments"][0]["unclear"]=True
        self.client.put(f'/api/interviews/{d["id"]}',json=body)
        exported=self.client.get(f'/api/interviews/{d["id"]}/export?format=json').content
        r=self.client.post("/api/interviews",files={"transcript":("backup.json",exported)})
        self.assertEqual(r.status_code,200,r.text)
        imported=r.json()
        self.assertEqual(imported["segments"][0]["text"],"Corrected")
        self.assertTrue(imported["segments"][0]["unclear"])
        self.assertEqual(imported["original_segments"],d["original_segments"])
        self.assertNotEqual(imported["review_status"],"reviewed")

    def test_three_named_speakers_edit_export_and_reimport(self):
        raw = {"segments": [
            {"start": 0, "end": .4, "speaker_id": "voice-1", "text": "Hello"},
            {"start": .4, "end": .8, "speaker_id": "voice-2", "text": "Hi"},
            {"start": .8, "end": 1.2, "speaker_id": "voice-3", "text": "Welcome"},
        ]}
        response = self.client.post("/api/interviews", data={"speakers": "3",
                                    "speaker_names": json.dumps(["Asha", "Bilal", "Chitra"])},
                                    files={"transcript": ("three.json", json.dumps(raw).encode())})
        self.assertEqual(response.status_code, 200, response.text)
        document = response.json()
        self.assertEqual(document["expected_speakers"], 3)
        self.assertEqual(document["roles"], {"A": "Asha", "B": "Bilal", "C": "Chitra"})
        self.assertEqual([row["speaker"] for row in document["segments"]], ["A", "B", "C"])
        update = draft(document)
        update["roles"]["C"] = "Chitra Sharma"
        update["segments"][0]["speaker"] = "C"
        saved = self.client.put(f'/api/interviews/{document["id"]}', json=update)
        self.assertEqual(saved.status_code, 200, saved.text)
        for format_name in ("md", "txt"):
            exported = self.client.get(f'/api/interviews/{document["id"]}/export?format={format_name}')
            self.assertEqual(exported.status_code, 200)
            self.assertIn("C (Chitra Sharma)", exported.text)
        exported_json = self.client.get(f'/api/interviews/{document["id"]}/export?format=json').content
        imported = self.client.post("/api/interviews", data={"speakers": "1"},
                                    files={"transcript": ("again.json", exported_json)})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["expected_speakers"], 3)
        self.assertEqual(imported.json()["roles"]["C"], "Chitra Sharma")

    def test_speaker_names_and_labels_are_validated(self):
        for names in ('not json', '["A", "B", "C"]', '["A", 2]'):
            response = self.client.post("/api/interviews", data={"speakers": "2", "speaker_names": names},
                                        files={"audio": ("a.wav", wav_bytes(), "audio/wav")})
            self.assertEqual(response.status_code, 400, response.text)
        document = self.create(transcript=False)
        update = draft(document)
        update["segments"] = normalise_segments([{"start": 0, "end": .4, "speaker_id": "third", "text": "hi"}])
        update["segments"][0]["speaker"] = "C"
        response = self.client.put(f'/api/interviews/{document["id"]}', json=update)
        self.assertEqual(response.status_code, 400)

    def test_existing_recording_with_more_than_two_configured_speakers_loads(self):
        document = self.create(transcript=False)
        document["expected_speakers"] = 3
        document["roles"] = {"A": "One", "B": "Two"}
        self.app.state.store.write(document)
        reopened = self.client.get(f'/api/interviews/{document["id"]}').json()
        self.assertEqual(reopened["roles"], {"A": "One", "B": "Two", "C": "Unassigned"})
        self.assertEqual(self.client.put(f'/api/interviews/{document["id"]}', json=draft(reopened)).status_code, 200)

    def test_transcription_keeps_names_and_detected_third_speaker(self):
        raw = {"diarized_transcript": {"entries": [
            {"start_time_seconds": 0, "end_time_seconds": .2, "speaker_id": "one", "transcript": "One"},
            {"start_time_seconds": .2, "end_time_seconds": .4, "speaker_id": "two", "transcript": "Two"},
            {"start_time_seconds": .4, "end_time_seconds": .6, "speaker_id": "three", "transcript": "Three"},
        ]}}
        self.runner.run.return_value = raw
        created = self.client.post("/api/interviews", data={"speakers": "2",
                                   "speaker_names": '["Asha", "Bilal"]'},
                                   files={"audio": ("a.wav", wav_bytes(), "audio/wav")}).json()
        self.client.post(f'/api/interviews/{created["id"]}/transcribe', json={})
        self.app.state.jobs.futures[created["id"]].result(timeout=5)
        done = self.client.get(f'/api/interviews/{created["id"]}').json()
        self.assertEqual(done["expected_speakers"], 3)
        self.assertEqual(done["roles"], {"A": "Asha", "B": "Bilal", "C": "Unassigned"})
        self.assertEqual([row["speaker"] for row in done["segments"]], ["A", "B", "C"])
        self.assertEqual(self.runner.run.call_args.args[1], 2)

    def test_attach_audio_and_byte_range_playback(self):
        d=self.create(audio=False)
        r=self.client.post(f'/api/interviews/{d["id"]}/audio',files={"audio":("a.wav",wav_bytes())})
        self.assertEqual(r.status_code,200,r.text)
        r=self.client.get(f'/api/interviews/{d["id"]}/audio',headers={"Range":"bytes=0-43"})
        self.assertEqual(r.status_code,206)
        self.assertEqual(len(r.content),44)
        self.assertEqual(r.content[:4],b"RIFF")

    def test_full_file_preparation_exceeds_old_three_minute_limit(self):
        r=self.client.post("/api/interviews",files={"audio":("long.wav",wav_bytes(181))})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["audio"]["duration_seconds"],181)

    def test_empty_missing_or_invalid_segments_cannot_be_reviewed(self):
        d=self.create(transcript=False)
        self.assertEqual(self.client.post(f'/api/interviews/{d["id"]}/review',json={"revision":1}).status_code,400)
        d=self.create();body=draft(d);body["segments"][0]["start"]=1.5;body["segments"][0]["end"]=.1
        self.assertEqual(self.client.put(f'/api/interviews/{d["id"]}',json=body).status_code,400)
        body=draft(d);body["segments"][0]["end"]=100
        self.assertEqual(self.client.put(f'/api/interviews/{d["id"]}',json=body).status_code,400)

    def test_job_success_duplicate_click_and_identical_audio_cache(self):
        release=threading.Event();started=threading.Event()
        def run(folder,speakers,job_id,progress,stop):
            progress("processing",job_id="saved-provider-job");started.set();release.wait(3);return RAW
        self.runner.run.side_effect=run
        d=self.create(transcript=False)
        path=f'/api/interviews/{d["id"]}/transcribe'
        self.client.post(path,json={});self.assertTrue(started.wait(2))
        self.client.post(path,json={});release.set()
        self.app.state.jobs.futures[d["id"]].result(timeout=5)
        self.assertEqual(self.runner.run.call_count,1)
        done=self.client.get(f'/api/interviews/{d["id"]}').json()
        self.assertEqual(done["job"]["stage"],"completed")
        other=self.create(transcript=False)
        r=self.client.post(f'/api/interviews/{other["id"]}/transcribe',json={})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["job"]["reused_from"],d["id"])
        self.assertEqual(self.runner.run.call_count,1)

    def test_interrupted_job_and_explicit_resume_keep_provider_id(self):
        d=self.create(transcript=False)
        self.app.state.store.update_job(d["id"],stage="processing",job_id="original-provider-id")
        self.app.state.store.recover()
        recovered=self.app.state.store.load(d["id"])
        self.assertEqual(recovered["job"]["stage"],"needs_attention")
        self.runner.run.return_value=RAW
        self.assertEqual(self.client.post(f'/api/interviews/{d["id"]}/transcribe',json={}).status_code,409)
        self.client.post(f'/api/interviews/{d["id"]}/transcribe',json={"action":"resume"})
        self.app.state.jobs.futures[d["id"]].result(timeout=5)
        self.assertEqual(self.runner.run.call_args.args[2],"original-provider-id")

    def test_ambiguous_failure_is_persisted_and_sanitized(self):
        self.runner.run.side_effect=RuntimeError("APIKEY-private https://private-url.invalid")
        d=self.create(transcript=False)
        self.client.post(f'/api/interviews/{d["id"]}/transcribe',json={})
        self.app.state.jobs.futures[d["id"]].result(timeout=5)
        result=self.client.get(f'/api/interviews/{d["id"]}').json()
        self.assertEqual(result["job"]["stage"],"needs_attention")
        self.assertNotIn("APIKEY-private",result["job"]["message"])
        self.assertNotIn("private-url",result["job"]["message"])
        self.runner.run.assert_called_once()

    def test_invalid_provider_timing_preserves_raw_result_for_recovery(self):
        raw = copy.deepcopy(RAW)
        raw["diarized_transcript"]["entries"][0]["start_time_seconds"] = -1
        self.runner.run.return_value = raw
        d = self.create(transcript=False)
        self.client.post(f'/api/interviews/{d["id"]}/transcribe',json={})
        self.app.state.jobs.futures[d["id"]].result(timeout=5)
        saved = self.app.state.store.load(d["id"])
        self.assertEqual(saved["job"]["stage"], "needs_attention")
        raw_path = self.app.state.store.folder(d["id"]) / "raw.json"
        self.assertEqual(json.loads(raw_path.read_text(encoding="utf-8")),raw)

    def test_sarvam_adapter_pins_mode_disables_create_retries_and_resumes_without_creation(self):
        job=Mock();job.job_id="test-job";job.get_status.return_value=Mock(job_state="Completed")
        job.get_file_results.return_value={"successful":[{}]}
        def download(output_dir):atomic_json(Path(output_dir)/"0.json",RAW)
        job.download_outputs.side_effect=download
        service=Mock();service.create_job.return_value=job;service.get_job.return_value=job
        client=Mock(speech_to_text_job=service)
        with patch("sarvamai.SarvamAI",return_value=client):
            runner=SarvamRunner("dummy");folder=self.app.state.store.root
            self.assertEqual(runner.run(folder,2,None,Mock(),threading.Event()),RAW)
            args=service.create_job.call_args.kwargs
            self.assertEqual(args["model"],"saaras:v4");self.assertEqual(args["mode"],"translit")
            self.assertEqual(args["request_options"]["max_retries"],0)
            runner.run(folder,2,"existing-job",Mock(),threading.Event())
            service.create_job.assert_called_once();service.get_job.assert_called_with("existing-job")


if __name__ == "__main__": unittest.main()
