"use strict";
const $ = id => document.getElementById(id);
const activeStages = new Set(["queued", "submitting", "uploading", "starting", "processing", "downloading"]);
const MAX_SPEAKERS = 20;
const speakerLabels = count => Array.from({length: Math.min(MAX_SPEAKERS, Math.max(1, Number(count) || 2))}, (_, index) => String.fromCharCode(65 + index));
let current = null, interviews = [], dirty = false, editVersion = 0, saveTimer, saving = null;
let submissionAction = "new", lastDeleted = null, toastTimer, fetching = false;
let hosted = false, submissionReady = false;
function savedLabel() { return hosted ? "Saved on server" : "Saved locally"; }

function configureHosting(status) {
  hosted = status.local_only === false;
  if (!hosted) return;
  $("hosting-notice").textContent = "Team demo: everyone shares this workspace. Files and drafts are temporary and can disappear when the server sleeps or restarts. Export your work before leaving.";
  $("hosting-notice").hidden = false;
  const pill = document.querySelector(".local-pill");
  pill.replaceChildren(el("span", "dot"), document.createTextNode(" Team demo"));
  document.querySelector(".sidebar-bottom p").textContent = "Shared server workspace. Transcription: Sarvam.";
  const dialog = $("settings-dialog");
  dialog.querySelector(".dialog-eyebrow").textContent = "HOSTED SETUP";
  const steps = dialog.querySelector(".setup-steps");
  steps.replaceChildren(...[
    "The demo owner opens this service in the Render dashboard.",
    "Add SARVAM_API_KEY in Environment. Keep it out of GitHub.",
    "Save and redeploy the service, then refresh this page."
  ].map(text => el("li", "", text)));
  dialog.querySelector(".form-hint").textContent = "The key stays on the server. This demo uses one shared provider account; check available free credits before transcribing.";
}

async function api(path, options = {}) {
  const headers = {"X-Interview-Client": "local-ui", ...(options.headers || {})};
  if (options.body && !(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {...options, headers});
  if (!response.ok) {
    let detail;
    try { detail = (await response.json()).detail; } catch { detail = "The local service could not complete that action."; }
    throw new Error(typeof detail === "string" ? detail : "Check the times, text or file format, then try again.");
  }
  return response.json();
}
function showError(message) { $("global-error").textContent = message; $("global-error").hidden = false; }
function clearError() { $("global-error").hidden = true; }
function toast(message, undo = false) {
  clearTimeout(toastTimer); $("toast-message").textContent = message; $("undo-delete").hidden = !undo;
  $("toast").hidden = false; toastTimer = setTimeout(() => $("toast").hidden = true, undo ? 10000 : 4000);
}
function time(seconds) {
  const total = Math.max(0, Math.floor(seconds || 0));
  return `${String(Math.floor(total / 60)).padStart(2,"0")}:${String(total % 60).padStart(2,"0")}`;
}
function el(tag, className, text) {
  const node = document.createElement(tag); if (className) node.className = className;
  if (text !== undefined) node.textContent = text; return node;
}
async function refreshList() { interviews = await api("/api/interviews"); renderList(); }
function renderList() {
  const term = $("interview-search").value.toLowerCase();
  $("interview-count").textContent = interviews.length;
  const list = $("interview-list"); list.replaceChildren();
  const filtered = interviews.filter(d => d.title.toLowerCase().includes(term));
  for (const d of filtered) {
    const button = el("button", "interview-item" + (current?.id === d.id ? " selected" : ""));
    button.append(el("strong", "", d.title));
    const label = activeStages.has(d.job.stage) ? d.job.stage : d.review_status === "reviewed" ? "Reviewed" : "Draft";
    button.append(el("small", "", `${time(d.duration_seconds)} · ${label} · ${d.segment_count} segments`));
    button.addEventListener("click", () => openInterview(d.id)); list.append(button);
  }
  if (!filtered.length) list.append(el("p", "sidebar-empty", interviews.length ? "No matching recordings." : "Your recordings and drafts will appear here."));
}
function updateSaveStatus(message) { $("save-status").textContent = message; }
function renderUploadSpeakerNames() {
  const root = $("upload-speaker-names");
  const previous = Object.fromEntries([...root.querySelectorAll("input")].map(input => [input.dataset.speaker, input.value]));
  root.replaceChildren();
  for (const label of speakerLabels($("speakers").value)) {
    const field = el("label", "upload-speaker");
    const caption = el("span", "", `Speaker ${label}`);
    const input = el("input"); input.type = "text"; input.maxLength = 50;
    input.dataset.speaker = label; input.placeholder = "Name or role (optional)";
    input.value = previous[label] || "";
    field.append(caption, input); root.append(field);
  }
}
function renderSpeakerMap() {
  const labels = speakerLabels(current.expected_speakers);
  const root = $("speaker-map-list"); root.replaceChildren();
  const busy = activeStages.has(current.job.stage);
  for (const label of labels) {
    const field = el("label", "speaker-name");
    const badge = el("b", label === "B" ? "speaker-b" : "speaker-a", label);
    const input = el("input"); input.type = "text"; input.maxLength = 50;
    input.value = current.roles[label] === "Unassigned" ? "" : current.roles[label] || "";
    input.placeholder = "Name or role"; input.disabled = busy;
    input.setAttribute("aria-label", `Name for speaker ${label}`);
    input.addEventListener("input", () => {
      current.roles[label] = input.value.trim() || "Unassigned";
      $("segments").querySelectorAll(".segment").forEach(row => {
        if (row.querySelector(".segment-speaker").value === label)
          row.querySelector(".segment-role").textContent = current.roles[label];
      });
      changed();
    });
    field.append(badge, input); root.append(field);
  }
  $("speaker-actions").hidden = labels.length < 2;
  for (const id of ["swap-first", "swap-second"]) {
    const select = $(id); select.replaceChildren(...labels.map(label => new Option(label, label)));
    select.disabled = busy;
  }
  $("swap-second").value = labels[1] || labels[0];
}
function changed() {
  dirty = true; editVersion++; current.review_status = "draft";
  $("review-status").textContent = "Draft"; $("review-status").className = "badge";
  updateSaveStatus("Unsaved changes…"); clearTimeout(saveTimer);
  saveTimer = setTimeout(() => saveDraft(), 900); updateCounts();
}
function draftBody() {
  return {revision: current.revision, title: current.title, notes: current.notes,
          roles: current.roles, segments: current.segments};
}
async function saveDraft() {
  clearTimeout(saveTimer);
  if (saving) { await saving; if (dirty) return saveDraft(); return true; }
  if (!current || !dirty) return true;
  const id = current.id, version = editVersion, payload = structuredClone(draftBody());
  updateSaveStatus("Saving…");
  saving = (async () => {
    try {
      const saved = await api(`/api/interviews/${id}`, {method: "PUT", body: JSON.stringify(payload)});
      if (current?.id === id) {
        current.revision = saved.revision; current.reviewed_revision = saved.reviewed_revision;
        dirty = editVersion !== version;
        updateSaveStatus(dirty ? "Unsaved changes…" : savedLabel());
      }
      clearError(); await refreshList(); return true;
    } catch (error) { updateSaveStatus("Save failed · use Save draft to retry"); showError(error.message); return false; }
  })();
  const success = await saving; saving = null;
  if (success && dirty) return saveDraft();
  return success;
}
async function openInterview(id) {
  if (!await saveDraft()) return;
  try {
    const document = await api(`/api/interviews/${id}`);
    current = document; dirty = false; lastDeleted = null; clearError();
    $("player").pause(); renderWorkspace(true); renderList();
  } catch (error) { showError(error.message); }
}
function updateCounts() {
  if (!current) return;
  $("segment-count").textContent = `${current.segments.length} segments`;
  const words = current.segments.reduce((n, s) => n + (s.text.trim() ? s.text.trim().split(/\s+/).length : 0), 0);
  $("word-count").textContent = `${words.toLocaleString()} words`;
}
function renderJob() {
  const stage = current.job.stage, active = activeStages.has(stage), needsAttention = ["needs_attention", "failed"].includes(stage);
  const names = {queued:"Waiting for the transcription worker…",submitting:"Creating the Sarvam job…",uploading:"Uploading the recording to Sarvam…",starting:"Starting transcription…",processing:"Sarvam is transcribing this recording…",downloading:"Downloading the transcript…"};
  const messages = current.warnings.map(message => message.replace("Imported transcript: confirm it belongs to this recording; no automatic audio matching is implied.", "Check that the imported transcript matches this recording."));
  if (active) messages.unshift(names[stage]);
  else if (needsAttention) messages.unshift(current.job.message || "This transcription needs checking.");
  if (needsAttention && current.job.job_id) messages.push(`Saved job ID: ${current.job.job_id}`);
  $("job-notice").textContent = messages.join("\n"); $("job-notice").hidden = !messages.length;
  $("job-notice").className = "notice" + (needsAttention ? " error" : "");
  $("transcribe").hidden = current.original_segments.length > 0 || needsAttention;
  $("transcribe").disabled = active || !current.audio.available;
  $("resume-job").hidden = !needsAttention || !current.job.job_id;
  $("retry-job").hidden = !needsAttention;
  $("mark-reviewed").disabled = !current.segments.length || active;
  $("swap-speakers").disabled = active || !current.segments.length;
  $("save-draft").disabled = active;
  $("title").disabled = active; $("notes").disabled = active;
  $("speaker-map-list").querySelectorAll("input").forEach(input => input.disabled = active);
  $("swap-first").disabled = active; $("swap-second").disabled = active;
}
function renderWorkspace(changeAudio = false) {
  $("welcome").hidden = true; $("workspace").hidden = false;
  $("title").value = current.title; $("notes").value = current.notes;
  $("document-id").textContent = " / " + current.id.slice(0, 6).toUpperCase();
  const reviewed = current.review_status === "reviewed";
  $("review-status").textContent = reviewed ? "Reviewed" : current.review_status === "machine" ? "Needs review" : "Draft";
  $("review-status").className = "badge" + (reviewed ? " reviewed" : "");
  updateSaveStatus(savedLabel());
  $("audio-name").textContent = current.audio.original_filename || "Imported transcript · attach audio to listen";
  $("duration").textContent = time(current.audio.duration_seconds);
  $("player").hidden = !current.audio.available; $("no-audio").hidden = current.audio.available;
  if (changeAudio) {
    if (current.audio.available) $("player").src = `/api/interviews/${current.id}/audio`;
    else { $("player").removeAttribute("src"); $("player").load(); }
    $("player").playbackRate = Number($("speed").value);
  }
  renderSpeakerMap();
  renderJob(); renderSegments(); updateCounts();
  $("export-version").options[1].disabled = !current.reviewed_revision;
}
function seek(start) {
  if (!current.audio.available) { toast("Attach the recording to play this segment."); return; }
  const player = $("player"); player.currentTime = Math.min(start, Number.isFinite(player.duration) ? player.duration : start);
  player.play().catch(() => toast("Press Play to listen to the recording."));
}
function autoSize(textarea) { textarea.style.height = "auto"; textarea.style.height = `${Math.max(48, textarea.scrollHeight)}px`; }
function renderSegments() {
  const root = $("segments"); root.replaceChildren();
  const busy = activeStages.has(current.job.stage);
  $("transcript-empty").hidden = current.segments.length > 0;
  $("add-segment").hidden = !current.original_segments.length || busy;
  for (const segment of current.segments) {
    const row = el("article", "segment" + (segment.unclear ? " uncertain" : "")); row.dataset.segment = segment.id;
    const times = el("div", "segment-time"), seekButton = el("button", "seek-button", "▷ " + time(segment.start));
    seekButton.title = `Play from ${time(segment.start)}`; seekButton.addEventListener("click", () => seek(segment.start)); times.append(seekButton);
    const timeInputs = el("div", "time-inputs");
    for (const [key, name] of [["start", "In"], ["end", "Out"]]) {
      const label = el("label", "", name), input = el("input"); input.type = "number"; input.min = "0"; input.step = "0.01";
      input.value = segment[key]; input.title = `${key} time in seconds`; input.setAttribute("aria-label", `${key} time for ${time(segment.start)} segment`); input.disabled = busy;
      input.addEventListener("change", () => { segment[key] = Number(input.value); seekButton.textContent = "▷ " + time(segment.start); changed(); });
      label.append(input); timeInputs.append(label);
    }
    times.append(timeInputs);
    const main = el("div", "segment-main"), top = el("div", "segment-top"), select = el("select", "segment-speaker" + (segment.speaker === "B" ? " is-b" : ""));
    select.setAttribute("aria-label", `Speaker at ${time(segment.start)}`); select.disabled = busy;
    for (const label of [...speakerLabels(current.expected_speakers), "Unknown"]) select.add(new Option(label, label)); select.value = segment.speaker;
    const role = el("span", "segment-role", current.roles[segment.speaker] || "Unassigned");
    select.addEventListener("change", () => { segment.speaker = select.value; select.classList.toggle("is-b", select.value === "B"); role.textContent = current.roles[select.value] || "Unassigned"; changed(); });
    const remove = el("button", "delete-segment", "×"); remove.title = "Delete segment"; remove.setAttribute("aria-label", `Delete segment at ${time(segment.start)}`); remove.disabled = busy;
    remove.addEventListener("click", () => { const index = current.segments.findIndex(s => s.id === segment.id); lastDeleted = {segment: structuredClone(segment), index, interview: current.id}; current.segments.splice(index, 1); changed(); renderSegments(); toast("Row removed. Your original transcript is still saved.", true); });
    top.append(select, role, remove);
    const text = el("textarea", "segment-text"); text.value = segment.text; text.rows = 1; text.spellcheck = false; text.disabled = busy;
    text.setAttribute("aria-label", `Transcript at ${time(segment.start)}`);
    text.addEventListener("input", () => { segment.text = text.value; autoSize(text); changed(); });
    const flags = el("div", "row-flags");
    for (const [key, caption] of [["unclear", "Needs checking"], ["overlap", "Overlap"]]) {
      const label = el("label"), checkbox = el("input"); checkbox.type = "checkbox"; checkbox.checked = segment[key]; checkbox.disabled = busy;
      checkbox.addEventListener("change", () => { segment[key] = checkbox.checked; row.classList.toggle("uncertain", segment.unclear); changed(); }); label.append(checkbox, document.createTextNode(caption)); flags.append(label);
    }
    main.append(top, text, flags); row.append(times, main); root.append(row);
  }
  requestAnimationFrame(() => root.querySelectorAll("textarea").forEach(autoSize));
}
function openUpload(importFocus = false) {
  $("upload-form").reset(); $("audio-input-name").textContent = "Choose an audio recording"; $("upload-error").hidden = true;
  renderUploadSpeakerNames();
  $("upload-dialog").showModal(); $(importFocus ? "transcript-input" : "new-title").focus();
}
async function showSubmission(action) {
  if (!submissionReady) { showError("The running server is an older version. Restart PHONELYX, then reload this page."); return; }
  if (!await saveDraft()) return;
  submissionAction = action; $("transcribe-form").reset(); $("transcribe-error").hidden = true;
  $("submission-speakers").textContent = current.expected_speakers;
  const resume = action === "resume", retry = action === "retry";
  $("transcribe-heading").textContent = resume ? "Resume the saved job?" : retry ? "Start a new request?" : "Ready to transcribe?";
  $("transcribe-description").textContent = resume ? "Check the saved Sarvam job and retrieve its results. No new job is created. An accepted job may still need its audio uploaded and processing started." : retry ? "Check the existing job in your Sarvam dashboard first. A timed-out job may still have consumed credits. This action creates a new request." : "The full recording will be sent to Sarvam for Roman Hinglish transcription and speaker labels.";
  $("transcribe-submit").textContent = resume ? "Resume saved job" : retry ? "Start a new request" : "Start transcription";
  $("transcribe-dialog").showModal();
}

$("new-interview").onclick = () => openUpload(); $("welcome-new").onclick = () => openUpload();
$("welcome-import").onclick = () => openUpload(true); $("welcome-import-link").onclick = () => openUpload(true);
$("settings-button").onclick = () => $("settings-dialog").showModal();
document.querySelectorAll("[data-close]").forEach(button => button.onclick = () => $(button.dataset.close).close());
$("interview-search").oninput = renderList;
$("speakers").oninput = renderUploadSpeakerNames;
$("audio-input").onchange = () => $("audio-input-name").textContent = $("audio-input").files[0]?.name || "Choose an audio recording";
$("title").oninput = () => { current.title = $("title").value; changed(); };
$("notes").oninput = () => { current.notes = $("notes").value; changed(); };
$("speed").onchange = () => $("player").playbackRate = Number($("speed").value);
$("swap-speakers").onclick = () => {
  const first = $("swap-first").value, second = $("swap-second").value;
  if (first === second) { toast("Choose two different speakers."); return; }
  for (const segment of current.segments) {
    if (segment.speaker === first) segment.speaker = second;
    else if (segment.speaker === second) segment.speaker = first;
  }
  changed(); renderSegments();
};
$("save-draft").onclick = async () => { if (await saveDraft()) toast(hosted ? "Draft saved on server." : "Draft saved locally."); };
$("undo-delete").onclick = () => { if (lastDeleted?.interview === current?.id) { current.segments.splice(Math.min(lastDeleted.index, current.segments.length), 0, lastDeleted.segment); lastDeleted = null; changed(); renderSegments(); toast("Segment restored."); } };
$("add-segment").onclick = () => {
  const last = current.segments.at(-1), duration = current.audio.duration_seconds || 0;
  const start = Math.min(last?.end || 0, duration);
  current.segments.push({id: crypto.randomUUID().replaceAll("-", ""),start,end:Math.min(start + 1,duration),speaker:"Unknown",provider_speaker:null,text:"",unclear:false,overlap:false});
  changed(); renderSegments(); const lastRow = $("segments").lastElementChild; lastRow?.scrollIntoView({block:"center",behavior:"smooth"}); lastRow?.querySelector("textarea").focus();
};
$("mark-reviewed").onclick = async () => {
  if (!await saveDraft()) return;
  const id = current.id, version = editVersion;
  try {
    const reviewed = await api(`/api/interviews/${id}/review`,{method:"POST",body:JSON.stringify({revision:current.revision})});
    if (current?.id === id) {
      current.reviewed_revision = reviewed.reviewed_revision;
      if (editVersion === version && !dirty) { current = reviewed; renderWorkspace(); }
    }
    await refreshList(); toast("Reviewed snapshot saved.");
  } catch (error) { showError(error.message); }
};
$("upload-form").onsubmit = async event => {
  event.preventDefault(); if (!await saveDraft()) return;
  const form = new FormData($("upload-form"));
  for (const name of ["audio", "transcript"]) if (!form.get(name)?.size) form.delete(name);
  if (!form.get("audio") && !form.get("transcript")) { $("upload-error").textContent = "Choose a recording or a transcript JSON."; $("upload-error").hidden = false; return; }
  const count = Number(form.get("speakers"));
  if (!Number.isInteger(count) || count < 1 || count > MAX_SPEAKERS) {
    $("upload-error").textContent = "Choose between 1 and 20 speakers."; $("upload-error").hidden = false; return;
  }
  form.set("speaker_names", JSON.stringify([...$("upload-speaker-names").querySelectorAll("input")].map(input => input.value.trim())));
  if (!form.get("title").trim()) form.set("title","Untitled recording");
  $("upload-submit").disabled = true; $("upload-submit").textContent = "Preparing workspace…";
  try {
    current = await api("/api/interviews",{method:"POST",body:form}); dirty = false;
    $("upload-dialog").close(); renderWorkspace(true); await refreshList(); toast("Recording added. Ready when you are.");
  } catch (error) { $("upload-error").textContent = error.message; $("upload-error").hidden = false; }
  finally { $("upload-submit").disabled = false; $("upload-submit").textContent = "Open workspace ↗"; }
};
$("attach-audio").onchange = async event => {
  if (!event.target.files[0] || !current || !await saveDraft()) return;
  const form = new FormData(); form.append("audio",event.target.files[0]);
  toast("Preparing the attached recording…");
  try { current = await api(`/api/interviews/${current.id}/audio`,{method:"POST",body:form}); renderWorkspace(true); await refreshList(); toast("Audio attached. Confirm it matches this transcript."); } catch(error) { showError(error.message); }
  event.target.value = "";
};
$("transcribe").onclick = () => showSubmission("new"); $("resume-job").onclick = () => showSubmission("resume"); $("retry-job").onclick = () => showSubmission("retry");
$("transcribe-form").onsubmit = async event => {
  event.preventDefault(); $("transcribe-submit").disabled = true;
  try {
    current = await api(`/api/interviews/${current.id}/transcribe`, {method:"POST",body:JSON.stringify({action:submissionAction})});
    $("transcribe-dialog").close(); renderWorkspace(); await refreshList();
  } catch (error) { $("transcribe-error").textContent = error.message; $("transcribe-error").hidden = false; }
  finally { $("transcribe-submit").disabled = false; }
};
$("export-button").onclick = async () => { if (!await saveDraft()) return; $("export-dialog").showModal(); };
$("export-form").onsubmit = async event => {
  event.preventDefault(); if (!await saveDraft()) return;
  try {
    const response = await fetch(`/api/interviews/${current.id}/export?format=${$("export-format").value}&version=${$("export-version").value}`);
    if (!response.ok) throw new Error((await response.json()).detail);
    const link = el("a"), url = URL.createObjectURL(await response.blob()); link.href = url;
    link.download = `interview-${current.id.slice(0,8)}.${$("export-format").value}`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url),1000);
    $("export-dialog").close(); toast("Transcript exported.");
  } catch (error) { showError(error.message); }
};
let lastHighlight = "";
$("player").ontimeupdate = () => {
  if (!current) return;
  const seconds = $("player").currentTime;
  const ids = current.segments.filter(s => s.start <= seconds && s.end >= seconds).map(s => s.id);
  if (ids.join() === lastHighlight) return; lastHighlight = ids.join();
  $("segments").querySelectorAll(".segment").forEach(row => row.classList.toggle("active",ids.includes(row.dataset.segment)));
};
window.addEventListener("beforeunload", event => { if (dirty) { event.preventDefault(); event.returnValue = ""; } });
setInterval(async () => {
  if (!current || !activeStages.has(current.job.stage) || fetching || dirty || saving) return;
  fetching = true; const id = current.id;
  try {
    const result = await api(`/api/interviews/${id}`);
    if (current?.id !== id) return;
    const completed = !activeStages.has(result.job.stage); current = result;
    if (completed) { renderWorkspace(); await refreshList(); }
    else renderJob();
  } catch (error) { showError("Connection interrupted. Reopen the app and resume the saved job if needed."); }
  finally { fetching = false; }
}, 2000);
(async () => {
  try {
    const status = await api("/api/status");
    submissionReady = status.submission_contract === "button_only";
    configureHosting(status);
    $("key-status").textContent = status.key_configured ? "Sarvam key configured" : hosted ? "Transcription not configured" : "Add Sarvam API key";
    $("key-dot").classList.toggle("amber",!status.key_configured);
    await refreshList();
    // Reopening the app never submits audio. Keep its initial page a recording list.
  } catch (error) { showError("Cannot reach PHONELYX. Check that the service is running, then refresh."); }
})();
