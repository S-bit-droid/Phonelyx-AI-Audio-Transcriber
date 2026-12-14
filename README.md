# PHONELYX

A local browser app for transcribing interview recordings into Roman Hinglish,
reviewing speaker-labelled segments, and exporting a corrected transcript. It
uses Sarvam Saaras v4 in `translit` mode for new transcriptions. You can also
import an existing transcript without making an API request.

## What it does

- Upload MP3, WAV or M4A recordings, up to 100 MB and 35 minutes.
- Choose 1 to 20 speakers and enter optional names when uploading a recording.
- Transcribe with timestamps and speaker labels, then listen and correct each segment.
- Edit speaker names or labels, mark unclear speech and overlap, and save reviewed versions.
- Import Studio JSON, Sarvam results, or a compatible Kaggle `results.json` file.
- Export the current or reviewed transcript as Markdown, plain text or JSON.
- Resume a saved provider job after an interrupted session.

Speaker labels and timestamps need human review, especially when people speak
over one another or there is background noise. The app does not translate or
summarise the transcript.

## Run locally

Install Python 3.12 and start the app from this folder. On Windows, double-click
`Start-Transcriber.cmd` or run:

```powershell
.\Start-Transcriber.ps1
```

The launcher creates `.venv`, installs `requirements.txt`, and opens
<http://127.0.0.1:8766>. Keep the terminal open while using the app. If that
port is occupied, run `./Start-Transcriber.ps1 -Port 8767` in PowerShell.

For a manual start on other systems:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

### Set up transcription

Copy `.env.example` to `.env`, then set `SARVAM_API_KEY` in `.env`. Restart the
app after changing the key. Keep `.env` private. You can instead set the process
`SARVAM_API_KEY` environment variable or use `local_config.py`. The process
variable takes precedence, followed by `.env` and then `local_config.py`. An
explicitly blank value also takes precedence.

Importing, editing and exporting work without a key.
New transcription sends the recording to Sarvam and may consume account credits.
Check the provider's current terms and your balance before starting a job.

## Typical workflow

1. Add a recording, an existing transcript, or both. Set the speaker count and names.
2. Start transcription when you are ready to send the recording to Sarvam.
3. Play the recording and correct the segments, speaker labels and timestamps.
4. Save a draft, mark it reviewed, then export Markdown, text or JSON.

The app stores interviews under `runtime/interviews/`. This folder can contain
original audio, prepared audio, machine output and your edits. It is ignored by
Git, but it is **not encrypted**. Back up the whole interview folder if you need
the recording as well as the transcript. JSON exports do not contain audio or
the API key.

## Project layout

| Path | Purpose |
| --- | --- |
| `app.py` | FastAPI routes and request validation |
| `transcriber/` | Audio preparation, Sarvam jobs, storage and export |
| `static/` | Browser interface and bundled open-license fonts |
| `run.py` | Local launcher |
| `render_app.py`, `render.yaml` | Optional password-protected hosted demo |
| `tests/` | Offline checks using synthetic data and mocked provider calls |

## Optional hosted demo

`render.yaml` is an example deployment configuration. Set `DEMO_USERNAME` and
`DEMO_PASSWORD` (at least 20 characters) in the host's environment. Set
`SARVAM_API_KEY` there only if hosted transcription is needed. Do not place
credentials in the repository. The hosted mode uses one shared workspace;
the example `/tmp` data directory is temporary and should not be used for
important recordings.

## Checks

Run the offline test suite from the repository root:

```bash
python -m unittest discover -s tests -v
node --check static/app.js
```

The tests use temporary folders, synthetic audio and mocks. They do not send
audio to Sarvam. For a visual check, start the app and import a non-sensitive
sample recording and transcript.

Screenshots will be added after the public repo is set up.
