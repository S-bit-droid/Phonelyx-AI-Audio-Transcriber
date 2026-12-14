import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from .sarvam import ProviderFailure, SarvamRunner, safe_failure
from .storage import Conflict, atomic_json, normalise_segments

ACTIVE = {"queued", "submitting", "uploading", "starting", "processing", "downloading"}


class Jobs:
    def __init__(self, store, key, runner=None):
        self.store = store
        self.key = key
        self.runner = runner or SarvamRunner(key)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="transcription")
        self.stop = threading.Event()
        self.futures = {}

    def submit(self, identifier, *, confirmed=False, action="new"):
        with self.store.lock:
            d = self.store.load(identifier)
            if d["job"]["stage"] in ACTIVE:
                return d  # Double click or refresh: keep the existing request.
            if d["segments"] or d["original_segments"]:
                return d  # Never replace edits by silently retranscribing.
            if not d["audio"].get("available"):
                raise ValueError("Attach the recording before transcribing.")
            if action == "resume" and not d["job"].get("job_id"):
                raise ValueError("No saved provider job ID. Check the provider dashboard; starting a new request may duplicate usage.")
            if action == "new" and d["job"]["stage"] in {"needs_attention", "failed"}:
                raise Conflict("Check/resume the existing job, or explicitly choose Start a new request after checking the dashboard.")
            # Reuse an identical successful result without requiring credentials or credits.
            for item in self.store.list():
                other = self.store.load(item["id"])
                same = (other["id"] != identifier and other["audio"].get("prepared_sha256") == d["audio"].get("prepared_sha256")
                        and other["expected_speakers"] == d["expected_speakers"] and other["model"] == d["model"])
                if same and other["original_segments"] and other["job"].get("origin") in {"sarvam_live", "cached"}:
                    raw_path = self.store.folder(other["id"]) / "raw.json"
                    raw = json.loads(raw_path.read_text(encoding="utf-8")) if raw_path.exists() else {"reused_from": other["id"]}
                    self.store.complete(identifier, raw, copy.deepcopy(other["original_segments"]), other["warnings"])
                    return self.store.update_job(identifier, origin="cached", reused_from=other["id"], message="Reused the saved machine transcript for identical audio/settings. No API request made.")
                if same and other["job"]["stage"] in ACTIVE | {"needs_attention"}:
                    raise Conflict("This recording already has an active/unresolved job in another interview. Open that interview instead.")
            if not confirmed:
                raise ValueError("Confirm permission to send this audio and sufficient free Sarvam credits before proceeding.")
            if not self.key:
                raise ValueError("Set the Sarvam API key in the app configuration, then restart the app.")
            job_id = d["job"].get("job_id") if action == "resume" else None
            if action == "retry":
                history = list(d.get("job_history", []))
                history.append(copy.deepcopy(d["job"]))
                d["job_history"] = history
                self.store.write(d)
            self.store.update_job(identifier, stage="queued", job_id=job_id,
                                  message="Resuming the saved job." if job_id else "Waiting for the local worker.")
            self.futures[identifier] = self.executor.submit(self._run, identifier, job_id)
            return self.store.load(identifier)

    def _run(self, identifier, job_id):
        def progress(stage, **changes):
            self.store.update_job(identifier, stage=stage, message="", **changes)
        try:
            d = self.store.load(identifier)
            raw = self.runner.run(self.store.folder(identifier), d["expected_speakers"], job_id, progress, self.stop)
            atomic_json(self.store.folder(identifier) / "raw.json", raw)
            segments = normalise_segments((raw.get("diarized_transcript") or {}).get("entries") or [])
            warnings = []
            duration = d["audio"]["duration_seconds"]
            if any(s["end"] > duration for s in segments):
                warnings.append("Some provider timestamps extend beyond the recording; check before marking reviewed.")
            if any(s["speaker"] == "Unknown" for s in segments):
                warnings.append("Some speaker labels need manual mapping.")
            self.store.complete(identifier, raw, segments, warnings)
            if segments:
                self.store.update_job(identifier, origin="sarvam_live")
        except Exception as error:
            self.store.update_job(identifier,
                                  stage="failed" if isinstance(error, ProviderFailure) else "needs_attention",
                                  message=safe_failure(error))

    def close(self):
        self.stop.set()
        self.executor.shutdown(wait=False, cancel_futures=True)
