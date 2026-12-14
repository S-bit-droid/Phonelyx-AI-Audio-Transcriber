# Phonelyx

Phonelyx turns a recording into an editable transcript. It is built for Hindi
and English conversations written in Roman script. You can listen to the audio,
correct the words and speaker labels, and export the result when you are happy
with it. The app runs in your browser on your own computer.

New transcriptions use Sarvam Saaras v4 in `translit` mode. You can also import
an existing transcript and edit it without sending another request to Sarvam.

## What you can do

- Upload MP3, WAV or M4A audio, up to 100 MB and 35 minutes.
- Choose 1 to 20 speakers and enter their names when adding a recording.
- Play the recording while editing timestamped transcript segments.
- Correct speaker names and labels, and flag unclear or overlapping speech.
- Save a draft or a reviewed version of the transcript.
- Import a Phonelyx JSON export, Sarvam output or compatible Kaggle `results.json`.
- Export the current or reviewed transcript as Markdown, plain text or JSON.
- Resume a saved Sarvam job if the app closes before it finishes.

Speaker labels and timestamps still need checking, especially when voices
overlap or the recording is noisy. Phonelyx does not translate or summarise the
transcript.

## Screenshots

**Home screen.** Start a recording or reopen a saved transcript.

![Phonelyx home screen](Demo%20screenshots/1.jpeg)

**Add a recording.** Set the speaker count and names, then choose the audio file.

![Recording upload with speaker names](Demo%20screenshots/2.jpeg)

**Transcript workspace.** Listen to the recording and work through its segments.

![Transcript workspace with audio player](Demo%20screenshots/3.jpeg)

**Review the text.** Correct speaker labels, timing and words before exporting.

![Editable transcript segments](Demo%20screenshots/4.jpeg)

## Run locally

Install Python 3.12, then start the app from the project folder. On Windows,
double-click `Start-Transcriber.cmd` or run:

```powershell
.\Start-Transcriber.ps1
```

The launcher creates a Python environment, installs the dependencies and opens
<http://127.0.0.1:8766>. Keep the terminal open while using the app. If that
port is busy, run `.\Start-Transcriber.ps1 -Port 8767` instead.

For a manual start on other systems:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

### Set up transcription

Copy `.env.example` to `.env` and add your Sarvam API key:

```dotenv
SARVAM_API_KEY="your-key-here"
```

Restart Phonelyx after changing `.env`. Keep the file private. A process
environment variable named `SARVAM_API_KEY` takes priority over `.env`, which
takes priority over `local_config.py`.

You do not need a key to import, edit or export transcripts. New transcription
sends the recording to Sarvam and may use your account credits. Review the data
retention setting in your Sarvam account if it matters for your recording.
Phonelyx does not change that setting.

## Typical workflow

1. Add a recording, an existing transcript, or both. Set the speaker count and names.
2. Start transcription, or open an imported transcript for editing.
3. Listen back and correct the words, speakers and timestamps.
4. Save your changes, mark the transcript reviewed and export it.

Phonelyx saves recordings and drafts in `runtime/interviews/`. This folder is
ignored by Git and is not encrypted. Back it up if you need to keep the audio
as well as the transcript. A JSON export contains the transcript and editing
details, but no audio or API key.

## Project layout

| Path | Purpose |
| --- | --- |
| `app.py` | FastAPI routes and request validation |
| `transcriber/` | Audio preparation, Sarvam jobs, storage and export |
| `static/` | Browser interface and bundled fonts |
| `Demo screenshots/` | Images used in this README |
| `run.py` | Local launcher |
| `render_app.py`, `render.yaml` | Optional password-protected hosted demo |
| `tests/` | Offline checks using synthetic data and mocked provider calls |

## Optional hosted demo

`render.yaml` contains an optional Render setup for a team demo. Set
`DEMO_USERNAME` and `DEMO_PASSWORD` in Render's environment settings. The
password must be at least 20 characters. Add `SARVAM_API_KEY` there if you want
to transcribe on the hosted app. A local `.env` file is not used by Render.
The hosted demo has one shared workspace and temporary storage, so export work
you want to keep.

## Checks

Run the offline test suite from the repository root:

```bash
python -m unittest discover -s tests -v
```

The tests use temporary folders, synthetic audio and mocked provider calls.
They do not send audio to Sarvam. If Node.js is installed, you can also run
`node --check static/app.js` to check the browser script's syntax.
