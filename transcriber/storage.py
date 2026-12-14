import copy
import json
import math
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

MODEL = {"provider": "sarvam", "model": "saaras:v4", "mode": "translit",
         "language": "hi-IN", "diarization": True, "decision": "DEC-021"}
SPEAKER_LABELS = tuple(chr(code) for code in range(ord("A"), ord("T") + 1))
LABELS = set(SPEAKER_LABELS) | {"Unknown"}


def speaker_labels(count):
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= len(SPEAKER_LABELS):
        raise ValueError("Choose between 1 and 20 speakers.")
    return SPEAKER_LABELS[:count]


def now():
    return datetime.now(timezone.utc).isoformat()


class Conflict(ValueError):
    pass


def atomic_json(path, document):
    path = Path(path)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(document, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def normalise_segments(items):
    if not isinstance(items, list) or len(items) > 10000:
        raise ValueError("Transcript must contain at most 10,000 segments.")
    mapping, output = {}, []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each transcript segment must be a JSON object.")
        start = item.get("start", item.get("start_time_seconds"))
        end = item.get("end", item.get("end_time_seconds"))
        if not all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n)
                   for n in (start, end)) or start < 0 or end < start:
            raise ValueError("Each segment needs valid nonnegative start/end times.")
        speaker = item.get("speaker", item.get("speaker_id"))
        if speaker is not None:
            speaker = str(speaker)
            if speaker not in mapping:
                mapping[speaker] = (SPEAKER_LABELS[len(mapping)]
                                    if len(mapping) < len(SPEAKER_LABELS) else "Unknown")
        text = str(item.get("text", item.get("transcript", "")))
        if len(text) > 30000:
            raise ValueError("A transcript row is too long.")
        output.append({"id": uuid.uuid4().hex, "start": float(start), "end": float(end),
                       "speaker": mapping.get(speaker, "Unknown"), "provider_speaker": speaker,
                       "text": text, "unclear": False, "overlap": False})
    return output


def import_document(raw):
    """Accept our own JSON, raw Sarvam JSON, or a notebook results.json."""
    if isinstance(raw, list):
        raw = next((r for r in raw if isinstance(r, dict) and r.get("candidate") == "sarvam_translit"), None)
        if raw is None:
            raise ValueError("No Sarvam translit result found in that results file.")
    if not isinstance(raw, dict):
        raise ValueError("Choose a transcript JSON object or notebook results file.")
    if raw.get("schema_version") == 1 and "segments" in raw:
        if not isinstance(raw.get("roles", {}), dict):
            raise ValueError("Speaker roles must be a JSON object.")
        segments = normalise_segments(raw["segments"])
        for out, supplied in zip(segments, raw["segments"]):
            out["speaker"] = supplied.get("speaker") if supplied.get("speaker") in LABELS else "Unknown"
            out["provider_speaker"] = supplied.get("provider_speaker")
            out["unclear"] = bool(supplied.get("unclear"))
            out["overlap"] = bool(supplied.get("overlap"))
        originals = raw.get("original_segments")
        if originals is not None:
            # Validate without replacing the archived values or their speaker labels.
            normalise_segments(originals)
        return segments, {"title": raw.get("title", "Imported recording"),
                          "notes": raw.get("notes", ""), "roles": raw.get("roles", {}),
                          "expected_speakers": raw.get("expected_speakers"),
                          "original_segments": originals, "model": raw.get("model")}
    items = raw.get("segments")
    if items is None:
        items = (raw.get("diarized_transcript") or {}).get("entries")
    if items is None:
        raise ValueError("That JSON has no timed transcript segments.")
    return normalise_segments(items), {"model": raw.get("spec")}


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def folder(self, identifier):
        if not re.fullmatch(r"[0-9a-f]{32}", identifier):
            raise FileNotFoundError("Interview not found.")
        return self.root / identifier

    def load(self, identifier):
        with self.lock:
            document = json.loads((self.folder(identifier) / "interview.json").read_text(encoding="utf-8"))
            # Earlier versions saved A/B names even when a larger speaker count was chosen.
            for label in speaker_labels(document.get("expected_speakers", 2)):
                document.setdefault("roles", {}).setdefault(label, "Unassigned")
            return document

    def write(self, document):
        with self.lock:
            atomic_json(self.folder(document["id"]) / "interview.json", document)

    def list(self):
        with self.lock:
            records = []
            for path in self.root.glob("*/interview.json"):
                try:
                    d = json.loads(path.read_text(encoding="utf-8"))
                    records.append({k: d[k] for k in ("id", "title", "updated_at", "review_status", "job")}
                                   | {"duration_seconds": d["audio"].get("duration_seconds"),
                                      "segment_count": len(d["segments"])})
                except (ValueError, OSError, KeyError):
                    continue
            return sorted(records, key=lambda d: d["updated_at"], reverse=True)

    def new(self, identifier, title, audio, segments=None, notes="", date="", speakers=2):
        segments = segments or []
        labels = speaker_labels(speakers)
        d = {"schema_version": 1, "id": identifier, "title": title.strip()[:160] or "Untitled recording",
             "interview_date": date[:40], "notes": notes[:10000], "created_at": now(), "updated_at": now(),
             "revision": 1, "review_status": "machine" if segments else "draft", "reviewed_revision": None,
             "roles": {label: "Unassigned" for label in labels}, "audio": audio,
             "model": dict(MODEL), "expected_speakers": speakers, "segments": segments,
             "original_segments": copy.deepcopy(segments), "warnings": [],
             "job": {"stage": "completed" if segments else "ready", "job_id": None, "message": ""}}
        self.write(d)
        return d

    def update_job(self, identifier, **changes):
        with self.lock:
            d = self.load(identifier)
            d["job"].update(changes)
            d["updated_at"] = now()
            self.write(d)
            return d

    def save_edits(self, identifier, payload):
        with self.lock:
            d = self.load(identifier)
            if payload["revision"] != d["revision"]:
                raise Conflict("This interview changed in another tab. Reload it before saving.")
            if d["job"]["stage"] in {"queued", "submitting", "uploading", "starting", "processing", "downloading"}:
                raise Conflict("Wait for transcription to finish before editing this interview.")
            labels = set(speaker_labels(d["expected_speakers"]))
            if set(payload["roles"]) != labels:
                raise ValueError("Speaker names must match this recording's speaker count.")
            segments = payload["segments"]
            normalise_segments(segments)
            seen = set()
            previous = {s["id"]: s for s in d["segments"]}
            for segment in segments:
                sid = segment["id"]
                if not re.fullmatch(r"[0-9a-f]{32}", sid) or sid in seen:
                    raise ValueError("Segment IDs must be unique.")
                seen.add(sid)
                if segment["speaker"] not in labels | {"Unknown"}:
                    raise ValueError("Choose a configured speaker or Unknown for each segment.")
                if segment["end"] > max(d["audio"].get("duration_seconds") or 0, 0) + 1:
                    raise ValueError("A segment extends beyond the recording. Correct its end time.")
                # Provider provenance is not editable from the browser.
                segment["provider_speaker"] = previous.get(sid, {}).get("provider_speaker")
            editable = {"title": payload["title"].strip()[:160] or "Untitled recording",
                        "notes": payload["notes"], "roles": payload["roles"], "segments": segments}
            changed = any(d[k] != v for k, v in editable.items())
            if changed:
                atomic_json(self.folder(identifier) / "previous-draft.json", d)
                d.update(editable)
                d["revision"] += 1
                d["updated_at"] = now()
                d["review_status"] = "draft"
                self.write(d)
            return d

    def mark_reviewed(self, identifier, revision):
        with self.lock:
            d = self.load(identifier)
            if d["revision"] != revision:
                raise Conflict("Save your latest changes before marking reviewed.")
            if not d["segments"]:
                raise ValueError("There is no transcript to review yet.")
            d["review_status"] = "reviewed"
            d["reviewed_revision"] = d["revision"]
            d["updated_at"] = now()
            atomic_json(self.folder(identifier) / "reviewed.json", d)
            self.write(d)
            return d

    def complete(self, identifier, raw, segments, warnings=None):
        with self.lock:
            d = self.load(identifier)
            atomic_json(self.folder(identifier) / "raw.json", raw)
            if not segments:
                self.update_job(identifier, stage="needs_attention", message="No timed speech returned. Review the provider result before retrying.")
                return
            detected = max((SPEAKER_LABELS.index(segment["speaker"]) + 1
                            for segment in segments if segment["speaker"] in SPEAKER_LABELS), default=0)
            if detected > d["expected_speakers"]:
                d["expected_speakers"] = detected
                for label in speaker_labels(detected):
                    d["roles"].setdefault(label, "Unassigned")
                warnings = list(warnings or []) + ["More speakers were detected than expected. Check their labels."]
            d["segments"] = segments
            d["original_segments"] = copy.deepcopy(segments)
            d["revision"] += 1
            d["review_status"] = "machine"
            d["reviewed_revision"] = None
            d["warnings"] = warnings or []
            d["job"].update(stage="completed", message="Transcription ready. Check the speaker mapping before review.")
            d["updated_at"] = now()
            self.write(d)

    def recover(self):
        with self.lock:
            for item in self.list():
                if item["job"]["stage"] in {"queued", "submitting", "uploading", "starting", "processing", "downloading"}:
                    self.update_job(item["id"], stage="needs_attention",
                                    message="The local app stopped during processing. Check/resume the saved job; a new request was not sent.")
