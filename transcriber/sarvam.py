"""The frozen Saaras v4 pipeline; submission is always an explicit user action."""
import json
import tempfile
import time
from pathlib import Path


class ProviderFailure(Exception):
    pass


class SarvamRunner:
    def __init__(self, key):
        self.key = key

    def run(self, folder, speakers, job_id, progress, stop):
        import httpx
        from sarvamai import SarvamAI
        # Disable SDK retries on creation to avoid duplicating a request after an
        # uncertain network response. Existing-job status checks are safe to repeat.
        with httpx.Client(timeout=60, follow_redirects=True) as transport:
            client = SarvamAI(api_subscription_key=self.key, httpx_client=transport)
            if job_id:
                job = client.speech_to_text_job.get_job(job_id)
                state = str(job.get_status().job_state).lower()
            else:
                progress("submitting", phase="submitting")
                job = client.speech_to_text_job.create_job(
                    model="saaras:v4", mode="translit", language_code="hi-IN",
                    with_diarization=True, num_speakers=speakers,
                    request_options={"max_retries": 0})
                progress("uploading", job_id=job.job_id, phase="created")
                state = "accepted"
            if state == "accepted":
                # An accepted job has not started. Re-uploading this same prepared.wav
                # replaces the same blob; it does not create a second transcription job.
                progress("uploading", phase="uploading")
                job.upload_files(file_paths=[str(Path(folder) / "prepared.wav")], timeout=300)
                progress("starting", phase="uploaded")
                job.start()
                progress("processing", phase="started")
            deadline = time.monotonic() + 1200
            while True:
                if stop.is_set():
                    raise InterruptedError("Local shutdown")
                state = str(job.get_status().job_state).lower()
                if state == "failed":
                    raise ProviderFailure("Sarvam reports this job failed. Check the provider dashboard before submitting another request.")
                if state == "completed":
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError("Awaiting provider")
                progress("processing", phase="started")
                stop.wait(3)
            if not job.get_file_results().get("successful"):
                raise ProviderFailure("The provider completed without a successful audio result.")
            progress("downloading", phase="completed")
            with tempfile.TemporaryDirectory(dir=folder, prefix="download-") as temporary:
                job.download_outputs(output_dir=temporary)
                documents = []
                for path in Path(temporary).rglob("*.json"):
                    raw = json.loads(path.read_text(encoding="utf-8-sig"))
                    if isinstance(raw, dict) and ("transcript" in raw or "diarized_transcript" in raw):
                        documents.append(raw)
                if len(documents) != 1:
                    raise ProviderFailure("Unexpected result layout. Keep the saved job ID for investigation.")
                return documents[0]


def safe_failure(error):
    """Never expose SDK exception bodies, tokens, URLs or request headers."""
    if isinstance(error, ProviderFailure):
        return str(error)
    status = getattr(error, "status_code", None)
    hints = {401: "Check the Sarvam API key.", 403: "Check account/model access.",
             429: "Check free credits and provider rate limits."}
    if status in hints:
        return hints[status] + " Check the saved job before retrying."
    if isinstance(error, TimeoutError):
        return "The provider has not finished within the local wait limit. Resume the saved job; do not submit it again."
    if isinstance(error, InterruptedError):
        return "Local processing stopped. Resume the saved job when the app is running again."
    return "The provider request could not be completed locally. Check the saved job ID and provider dashboard before retrying."
