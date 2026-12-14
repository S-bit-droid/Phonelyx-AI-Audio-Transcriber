import copy
import json


def timestamp(seconds):
    milliseconds = round(float(seconds) * 1000)
    minutes, milliseconds = divmod(milliseconds, 60000)
    seconds, milliseconds = divmod(milliseconds, 1000)
    return f"{minutes:02d}:{seconds:02d}.{milliseconds:03d}"


def export(document, kind):
    # Explicit fields keep future runtime configuration/credentials out of exports.
    fields = ("schema_version", "id", "title", "interview_date", "notes", "created_at", "updated_at",
              "revision", "review_status", "reviewed_revision", "roles", "model", "expected_speakers",
              "segments", "original_segments", "warnings")
    d = {k: copy.deepcopy(document[k]) for k in fields}
    d["audio"] = {k: v for k, v in document["audio"].items()
                  if k in {"duration_seconds", "source_sha256", "prepared_sha256", "sample_rate", "channels", "full_recording"}}
    d["provider_job_id"] = document["job"].get("job_id")
    if kind == "json":
        return json.dumps(d, ensure_ascii=False, indent=2), "application/json"
    status = "REVIEWED" if d["review_status"] == "reviewed" else "DRAFT (not reviewed)"
    rows = [d["title"], f"{status} | Revision {d['revision']}",
            f"A: {d['roles'].get('A', 'Unassigned')} | B: {d['roles'].get('B', 'Unassigned')}", ""]
    if kind == "md":
        rows[0] = "# " + rows[0].replace("\n", " ")
    for segment in d["segments"]:
        flags = "".join(f" [{label}]" for key, label in (("unclear", "unclear"), ("overlap", "overlap")) if segment.get(key))
        rows.append(f"[{timestamp(segment['start'])}–{timestamp(segment['end'])}] {segment['speaker']}{flags}: {segment['text']}")
        rows.append("")
    return "\n".join(rows), "text/markdown" if kind == "md" else "text/plain"
