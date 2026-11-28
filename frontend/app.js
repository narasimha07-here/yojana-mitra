const searchForm = document.querySelector("#search");
const query = document.querySelector("#query");
const scope = document.querySelector("#scope");
const schemeList = document.querySelector("#scheme-list");
const searchStatus = document.querySelector("#search-status");
const language = document.querySelector("#language");
const voice = document.querySelector("#voice-choice");
const voiceStatus = document.querySelector("#voice-status");
const recordButton = document.querySelector("#record");
const readButton = document.querySelector("#read");
const player = document.querySelector("#player");

let activeSearch;
let recording;
let latestAssessment = "";
let audioUrl;

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function link(label, url) {
  const anchor = element("a", label);
  anchor.href = url;
  return anchor;
}

async function request(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const message = typeof body.detail === "string" ? body.detail : "The request could not be completed.";
    throw new Error(message);
  }
  return response;
}

function post(data) {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
}

function documents(scheme) {
  const details = document.createElement("details");
  const items = document.createElement("ul");
  for (const name of scheme.documents) items.append(element("li", name));
  details.append(element("summary", "Documents to prepare"), items);
  return details;
}

function eligibilityForm(scheme) {
  const details = document.createElement("details");
  details.append(element("summary", "Check eligibility"));
  const questions = Object.entries(scheme.questions);
  if (!questions.length) {
    details.append(link("View eligibility on the official site", scheme.official_url));
    return details;
  }

  const form = document.createElement("form");
  const progress = element("p", "");
  progress.className = "question-progress";
  progress.setAttribute("aria-live", "polite");
  const label = element("label", "");
  label.htmlFor = scheme.slug + "-answer";
  const select = document.createElement("select");
  select.id = label.htmlFor;
  select.add(new Option("Not sure", ""));
  select.add(new Option("Yes", "yes"));
  select.add(new Option("No", "no"));

  const controls = document.createElement("div");
  controls.className = "question-actions";
  const back = element("button", "Back");
  back.className = "button secondary";
  back.type = "button";
  const next = element("button", "Continue");
  next.className = "button";
  next.type = "submit";
  controls.append(back, next);
  const assessment = document.createElement("div");
  assessment.className = "assessment";
  assessment.setAttribute("role", "status");

  const answers = Object.create(null);
  let index = 0;

  function renderQuestion(focus = false) {
    const [key, question] = questions[index];
    progress.textContent = "Question " + (index + 1) + " of " + questions.length;
    label.textContent = question;
    select.value = !Object.hasOwn(answers, key) || answers[key] === null ? "" : (answers[key] ? "yes" : "no");
    back.disabled = index === 0;
    next.textContent = index + 1 === questions.length ? "Check my answers" : "Continue";
    if (focus) select.focus();
  }

  function saveAnswer() {
    const [key] = questions[index];
    answers[key] = select.value === "" ? null : select.value === "yes";
  }

  back.addEventListener("click", () => {
    saveAnswer();
    index--;
    assessment.replaceChildren();
    renderQuestion(true);
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    saveAnswer();
    if (index + 1 < questions.length) {
      index++;
      renderQuestion(true);
      return;
    }

    next.disabled = true;
    back.disabled = true;
    select.disabled = true;
    assessment.textContent = "Checking your answers…";
    try {
      const response = await request("/api/eligibility/check", post({ slug: scheme.slug, answers }));
      const result = await response.json();
      if (!assessment.isConnected) return;

      latestAssessment = result.status + ". " + result.notice;
      readButton.disabled = voice.disabled;
      assessment.replaceChildren(element("p", latestAssessment));
      const list = document.createElement("ul");
      for (const condition of result.conditions) {
        const state = condition.answer === null ? "Needs confirmation" : (condition.answer ? "Yes" : "No");
        list.append(element("li", condition.question + " " + state));
      }
      assessment.append(list);
    } catch (error) {
      assessment.textContent = error.message;
    } finally {
      next.disabled = false;
      back.disabled = index === 0;
      select.disabled = false;
    }
  });

  form.className = "eligibility-form";
  form.append(progress, label, select, controls);
  renderQuestion();
  details.append(form, assessment);
  return details;
}

function schemeCard(scheme) {
  const card = document.createElement("article");
  card.className = "scheme-card";
  const meta = element("p", [scheme.level, scheme.coverage, scheme.category].join(" · "));
  meta.className = "scheme-meta";
  const links = document.createElement("div");
  links.className = "scheme-links";
  links.append(link("Official scheme details", scheme.official_url));
  if (scheme.application_url) links.append(link("Apply on the official site", scheme.application_url));
  if (scheme.form_url) links.append(link("Official application form", scheme.form_url));
  if (scheme.status_url) links.append(link("Check application status", scheme.status_url));
  card.append(meta, element("h3", scheme.title), element("p", scheme.summary), links);
  if (scheme.application_steps) card.append(element("p", scheme.application_steps));
  if (scheme.documents?.length) card.append(documents(scheme));
  card.append(eligibilityForm(scheme));
  return card;
}

async function search() {
  activeSearch?.abort();
  const controller = new AbortController();
  activeSearch = controller;
  searchStatus.textContent = "Searching…";
  try {
    const params = new URLSearchParams(new FormData(searchForm));
    const response = await request("/api/schemes?" + params, { signal: controller.signal });
    const schemes = await response.json();
    if (activeSearch !== controller) return;
    latestAssessment = "";
    readButton.disabled = true;
    schemeList.replaceChildren(...schemes.map(schemeCard));
    searchStatus.textContent = schemes.length ? "" : "No schemes found. Try a different keyword.";
  } catch (error) {
    if (activeSearch === controller && error.name !== "AbortError") searchStatus.textContent = error.message;
  }
}

async function loadVoices() {
  try {
    const response = await request("/api/voice/catalogue");
    const catalogue = await response.json();
    language.replaceChildren();
    for (const [code, label] of Object.entries(catalogue.stt)) {
      language.add(new Option(label, code));
    }
    voice.replaceChildren();
    for (const item of catalogue.tts) {
      for (const locale of item.locales.filter(value => value.startsWith("en-"))) {
        voice.add(new Option(item.name + " · " + locale, JSON.stringify({ voice: item.id, locale })));
      }
    }

    language.disabled = !language.options.length;
    if (language.disabled) language.add(new Option("Transcription unavailable"));
    voice.disabled = !voice.options.length;
    if (voice.disabled) voice.add(new Option("Playback unavailable"));
    recordButton.disabled = language.disabled || !navigator.mediaDevices?.getUserMedia;
    readButton.disabled = voice.disabled || !latestAssessment;
    voiceStatus.textContent = catalogue.status || "";
  } catch (error) {
    voiceStatus.textContent = error.message;
  }
}

function release(state) {
  clearTimeout(state.timer);
  state.stream?.getTracks().forEach(track => track.stop());
  if (state.context && state.context.state !== "closed") {
    void state.context.close().catch(() => {});
  }
}

async function stopRecording() {
  const state = recording;
  if (!state) return;
  recording = undefined;
  release(state);
  recordButton.disabled = true;
  recordButton.textContent = "Record query";
  voiceStatus.textContent = "Transcribing…";
  try {
    const params = new URLSearchParams({ language: state.language });
    const response = await request("/api/voice/transcribe?" + params, {
      method: "POST",
      body: new Blob(state.parts, { type: "application/octet-stream" })
    });
    const { transcript } = await response.json();
    if (transcript) {
      query.value = transcript.slice(0, query.maxLength);
      voiceStatus.textContent = "Review your transcript and select Search.";
      query.focus();
    } else {
      voiceStatus.textContent = "No speech detected. Try a short query.";
    }
  } catch (error) {
    voiceStatus.textContent = error.message;
  } finally {
    recordButton.disabled = false;
  }
}

async function startRecording() {
  const state = { parts: [], language: language.value };
  recordButton.disabled = true;
  player.pause();
  try {
    state.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
    state.context = new AudioContext({ sampleRate: 16000 });
    if (state.context.sampleRate !== 16000) throw new Error("This browser could not open 16 kHz audio.");
    await state.context.audioWorklet.addModule("/static/pcm.js");
    const worklet = new AudioWorkletNode(state.context, "pcm-recorder");
    worklet.port.onmessage = event => {
      if (recording === state) state.parts.push(event.data);
    };
    state.context.createMediaStreamSource(state.stream).connect(worklet);
    worklet.connect(state.context.destination);
    recording = state;
    await state.context.resume();
    state.timer = setTimeout(stopRecording, 19000);
    recordButton.textContent = "Stop and transcribe";
    voiceStatus.textContent = "Recording…";
  } catch (error) {
    recording = undefined;
    release(state);
    voiceStatus.textContent = error.message;
  } finally {
    recordButton.disabled = false;
  }
}

async function playAssessment() {
  readButton.disabled = true;
  player.pause();
  try {
    const response = await request("/api/voice/speak", post({
      ...JSON.parse(voice.value), text: latestAssessment
    }));
    if (audioUrl) URL.revokeObjectURL(audioUrl);
    audioUrl = URL.createObjectURL(await response.blob());
    player.src = audioUrl;
    player.hidden = false;
    await player.play().catch(() => {});
    voiceStatus.textContent = "";
  } catch (error) {
    voiceStatus.textContent = error.message;
  } finally {
    readButton.disabled = voice.disabled || !latestAssessment;
  }
}

searchForm.addEventListener("submit", event => {
  event.preventDefault();
  void search();
});
scope.addEventListener("change", search);
recordButton.addEventListener("click", () => {
  void (recording ? stopRecording() : startRecording());
});
readButton.addEventListener("click", playAssessment);
window.addEventListener("pagehide", () => {
  if (recording) release(recording);
  if (audioUrl) URL.revokeObjectURL(audioUrl);
});

async function loadUpdates() {
  const status = document.querySelector("#updates-status");
  const list = document.querySelector("#updates-list");
  try {
    const response = await request("/api/updates");
    const updates = await response.json();
    for (const update of updates) {
      const item = document.createElement("li");
      const date = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
      const detected = element("time", date.format(new Date(update.detected_at)));
      detected.dateTime = update.detected_at;
      item.append(detected, element("p", update.summary), link("View official source", update.official_url));
      list.append(item);
    }
    status.textContent = updates.length ? "" : "No reviewed source updates yet.";
  } catch (error) {
    status.textContent = error.message;
  }
}

void search();
void loadVoices();
void loadUpdates();
