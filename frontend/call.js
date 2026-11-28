const phone = document.querySelector("#phone");
const main = document.querySelector(".call");
const status = document.querySelector("#call-status");
const words = document.querySelector("#call-words");
const end = document.querySelector("#end");
const official = document.querySelector("#official");
const officialDetail = document.querySelector("#official-detail");
const officialDetailHeading = document.querySelector("#official-detail-heading");
const officialDetailText = document.querySelector("#official-detail-text");
let active;
let model;
let gesture;
let moved = false;

if (main.dataset.voiceConfigured === "false") phone.setAttribute("aria-disabled", "true");

import("/static/phone-model.js?v=9").then(module => module.mountPhone(phone.querySelector(".model"), {
  dialed: () => { if (!active) void call(); },
  handset: on => { if (on) { if (!active) void call(); } else if (active) hangUp(); }
})).then(result => {
  model = result;
  model.lift(Boolean(active));
  phone.classList.add("model-ready");
}).catch(() => {});

function setStatus(label, state) {
  main.dataset.state = state;
  const indicator = document.createElement("span");
  indicator.setAttribute("aria-hidden", "true");
  status.replaceChildren(indicator, document.createTextNode(label));
}

async function api(path, session, body) {
  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    signal: session.abort.signal
  });
  if (!response.ok) {
    const failure = await response.json().catch(() => ({}));
    throw new Error(typeof failure.detail === "string" ? failure.detail : "The call could not connect.");
  }
  return response;
}

function logCallEvent(session, event, details = {}) {
  const callId = session.conversation?.state?.call_id;
  if (!callId) return;
  void fetch("/api/conversation/events", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      call_id: callId, turn_id: session.conversation.turn_id, event, ...details,
    }),
    keepalive: true,
  }).catch(() => {});
}

function voiceSocket(session, path) {
  const url = new URL(path, location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(url);
  socket.binaryType = "arraybuffer";
  session.sockets.add(socket);
  socket.addEventListener("close", () => session.sockets.delete(socket), { once: true });
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      socket.close();
      reject(new Error("The voice connection timed out."));
    }, 12000);
    socket.addEventListener("close", () => {
      clearTimeout(timer);
      reject(new Error("The voice connection closed."));
    }, { once: true });
    socket.addEventListener("message", ({ data }) => {
      clearTimeout(timer);
      try {
        const event = JSON.parse(data);
        if (event.type === "ready") resolve(socket);
        else reject(new Error(event.detail || "The voice connection failed."));
      } catch (error) {
        socket.close();
        reject(error);
      }
    }, { once: true });
  });
}

function recognitionSocket(session) {
  if (session.listener?.readyState === WebSocket.OPEN) return Promise.resolve(session.listener);
  if (!session.connectingListener) {
    session.connectingListener = voiceSocket(session, "/api/voice/listen").then(socket => {
      session.listener = socket;
      return socket;
    }).finally(() => { session.connectingListener = null; });
  }
  return session.connectingListener;
}

function waitForAnswer(session, notice) {
  setStatus(notice || "Listening…", "listening");
  return new Promise((resolve, reject) => {
    const frames = [];
    const sentFrames = [];
    let speech = false;
    let lastVoice = performance.now();
    let quiet = 0;
    let hits = 0;
    let voicedMs = 0;
    let pending = 0;
    let finalising = false;
    let connecting = false;
    let recovering = false;
    let done = false;
    let socket;
    let partial;
    let timer = setTimeout(finalize, 12500);

    function finish(heard = null, error) {
      if (done) return;
      done = true;
      clearTimeout(timer);
      session.abort.signal.removeEventListener("abort", abort);
      socket?.removeEventListener("message", receive);
      socket?.removeEventListener("close", disconnected);
      session.recorder.port.onmessage = null;
      if (error) reject(error);
      else resolve(heard && { ...heard, voiced_ms: voicedMs, recognition_ms: Math.round(performance.now() - lastVoice) });
    }

    function abort() { finish(); }
    async function recognitionFailed(error, emptyFinal = null) {
      if (done || recovering) return;
      const terminal = /unconfigured|busy|credits|authorization/i.test(error.message);
      if (session.listener === socket) session.listener = null;
      socket?.removeEventListener("message", receive);
      socket?.removeEventListener("close", disconnected);
      socket?.close();
      if (terminal || !speech) {
        finish(null, error);
        return;
      }
      if (finalising && partial) {
        finish(partial);
        return;
      }
      recovering = true;
      clearTimeout(timer);
      session.recorder.port.onmessage = null;
      const audio = new Blob([...sentFrames, ...frames], { type: "application/octet-stream" });
      try {
        const response = await fetch("/api/voice/transcribe?language=auto", {
          method: "POST", body: audio,
          signal: AbortSignal.any([session.abort.signal, AbortSignal.timeout(7000)]),
        });
        if (!response.ok) throw error;
        const heard = await response.json();
        finish(heard.transcript?.trim() ? { ...heard, type: "final" } : partial || heard);
      } catch {
        if (partial) finish(partial);
        else if (emptyFinal) finish(emptyFinal);
        else finish(null, error);
      }
    }

    function disconnected() { recognitionFailed(new Error("Voice recognition disconnected.")); }
    function receive({ data }) {
      const event = JSON.parse(data);
      if (event.type === "error") recognitionFailed(new Error(event.detail));
      if (event.type === "partial" && speech && event.transcript?.trim()) {
        partial = { ...event, language: event.language || partial?.language };
      }
      if (event.type === "final" && finalising) {
        if (!event.transcript?.trim()) {
          if (partial) finish(partial);
          else void recognitionFailed(new Error("Empty voice transcript."), event);
        }
        else if (!event.language && partial?.language) {
          finish({ ...event, language: partial.language });
        } else finish(event);
      }
    }

    function transmit() {
      if (done || !pending || !socket) return;
      if (socket.readyState !== WebSocket.OPEN || socket.bufferedAmount > 128000) {
        disconnected();
        return;
      }
      const batch = new Uint8Array(pending);
      let offset = 0;
      for (const frame of frames) {
        batch.set(new Uint8Array(frame), offset);
        offset += frame.byteLength;
      }
      frames.length = 0;
      pending = 0;
      sentFrames.push(batch);
      socket.send(batch);
    }

    function sendFinal() {
      if (!socket || done) return;
      clearTimeout(timer);
      transmit();
      if (done || socket.readyState !== WebSocket.OPEN) {
        if (!done) disconnected();
        return;
      }
      timer = setTimeout(() => recognitionFailed(new Error("Voice recognition timed out.")), partial ? 1200 : 3600);
      setStatus("One moment…", "thinking");
      socket.send("finalize");
    }

    function finalize() {
      if (!speech) { finish(); return; }
      if (done || finalising) return;
      finalising = true;
      session.recorder.port.onmessage = null;
      sendFinal();
    }

    function startRecognition() {
      if (done || connecting || socket) return;
      connecting = true;
      recognitionSocket(session).then(connection => {
        if (done) return;
        socket = connection;
        if (socket.readyState !== WebSocket.OPEN) {
          disconnected();
          return;
        }
        socket.addEventListener("message", receive);
        socket.addEventListener("close", disconnected, { once: true });
        if (finalising) sendFinal();
        else transmit();
      }).catch(recognitionFailed);
    }

    session.abort.signal.addEventListener("abort", abort, { once: true });
    session.recorder.port.onmessage = ({ data: { pcm, energy } }) => {
      const now = performance.now();
      frames.push(pcm);
      pending += pcm.byteLength;
      if (energy > Math.max(.006, quiet * 2.6)) {
        hits++;
        voicedMs += pcm.byteLength * 1000 / (2 * session.context.sampleRate);
        lastVoice = now;
        if (hits >= 5) speech = true;
      } else if (!speech) {
        quiet = quiet * .98 + energy * .02;
        hits = Math.max(0, hits - 1);
      }
      if (!speech && pending > 9600) pending -= frames.shift().byteLength;
      if (speech && !socket) startRecognition();
      if (speech && pending >= 1280) transmit();
      if (speech && now - lastVoice > 520) finalize();
    };
  });
}

function speakLocally(text, locale, signal) {
  const synth = window.speechSynthesis;
  const local = synth?.getVoices().filter(voice => voice.localService === true) ?? [];
  const voice = local.find(item => item.lang === locale)
    ?? local.find(item => item.lang.split("-")[0] === locale.split("-")[0]);
  if (!voice || signal.aborted) return Promise.resolve(false);
  return new Promise(resolve => {
    const speech = new SpeechSynthesisUtterance(text);
    speech.voice = voice;
    speech.lang = voice.lang;
    const timer = setTimeout(stop, 20000);
    function finish(played) {
      clearTimeout(timer);
      signal.removeEventListener("abort", stop);
      resolve(played);
    }
    function stop() {
      synth.cancel();
      finish(false);
    }
    speech.onend = () => finish(true);
    speech.onerror = () => finish(false);
    signal.addEventListener("abort", stop, { once: true });
    synth.speak(speech);
  });
}

async function speak(session, text, locale) {
  if (active !== session || session.abort.signal.aborted) return;
  words.textContent = text;
  words.lang = locale;
  if (session.voices.length) {
    for (let attempt = 0; attempt < 2 && !session.abort.signal.aborted; attempt++) {
      try {
        if (await speakMurf(session, text, locale)) return;
        break;
      } catch (error) {
        session.speaker?.close();
        session.speaker = null;
        for (const source of session.playing) {
          try { source.stop(); } catch {}
        }
        session.playing.clear();
        if (error.receivedAudio) return "Audio was interrupted. The full reply is on screen.";
        // Reopen a dropped connection once, before any audio has played.
        const transient = /playback disconnected|voice connection (?:closed|timed out)/i.test(error.message);
        if (!transient) break;
      }
    }
  }
  if (!await speakLocally(text, locale, session.abort.signal)) {
    return "Audio is unavailable right now. The reply is on screen.";
  }
}

async function speakLogged(session, text, locale) {
  const began = performance.now();
  const notice = await speak(session, text, locale);
  if (active === session) {
    logCallEvent(session, "playback", {
      detail: notice || "completed", elapsed_ms: Math.round(performance.now() - began),
    });
  }
  return notice;
}

async function speakMurf(session, text, locale) {
  const language = locale.split("-")[0];
  const sameLanguage = candidate => candidate.split("-")[0] === language;
  const preferred = session.voices.find(item => item.locales.includes(locale));
  const voice = preferred ?? session.voices.find(item => item.locales.some(sameLanguage));
  if (!voice) return false;
  const selected = preferred ? locale : voice.locales.find(sameLanguage);
  setStatus("Yojana Mitra is speaking…", "speaking");
  words.textContent = text;
  words.lang = selected;
  if (session.speaker?.readyState !== WebSocket.OPEN) {
    session.speaker = await voiceSocket(session, "/api/voice/play");
  }
  const socket = session.speaker;
  if (session.abort.signal.aborted) { socket.close(); return true; }
  let receivedAudio = false;
  await new Promise((resolve, reject) => {
    let next = 0;
    let final = false;
    const timer = setTimeout(disconnected, 26000);
    const playing = session.playing;
    function finish(error) {
      clearTimeout(timer);
      socket.removeEventListener("message", receive);
      socket.removeEventListener("close", disconnected);
      session.abort.signal.removeEventListener("abort", abort);
      if (error) {
        error.receivedAudio = receivedAudio;
        reject(error);
      } else {
        resolve();
      }
    }
    function abort() { finish(); }
    function disconnected() { finish(new Error("Voice playback disconnected.")); }
    function receive({ data }) {
      if (typeof data === "string") {
        const event = JSON.parse(data);
        if (event.type === "error") finish(new Error(event.detail));
        if (event.type === "final") {
          clearTimeout(timer);
          final = true;
          if (!playing.size) finish();
        }
        return;
      }
      if (!(data instanceof ArrayBuffer) || data.byteLength < 2) return;
      receivedAudio = true;
      const samples = new DataView(data);
      const audio = session.context.createBuffer(1, Math.floor(samples.byteLength / 2), 24000);
      const channel = audio.getChannelData(0);
      for (let i = 0; i < channel.length; i++) channel[i] = samples.getInt16(i * 2, true) / 32768;
      const source = session.context.createBufferSource();
      source.buffer = audio;
      source.connect(session.context.destination);
      playing.add(source);
      source.onended = () => {
        playing.delete(source);
        source.disconnect();
        if (final && !playing.size) finish();
      };
      const start = Math.max(next, session.context.currentTime + (next ? .015 : .045));
      source.start(start);
      next = start + audio.duration;
    }
    if (socket.readyState !== WebSocket.OPEN) {
      disconnected();
      return;
    }
    session.abort.signal.addEventListener("abort", abort, { once: true });
    socket.addEventListener("message", receive);
    socket.addEventListener("close", disconnected, { once: true });
    socket.send(JSON.stringify({ text, locale: selected, voice: voice.id }));
  });
  return receivedAudio;
}

function hangUp(message = "Call ended") {
  const session = active;
  active = undefined;
  if (session) {
    logCallEvent(session, "call_end", { detail: message.slice(0, 300) });
    session.conversation = null;
    session.abort.abort();
    for (const source of session.playing) {
      try { source.stop(); } catch {}
    }
    for (const socket of session.sockets) socket.close();
    session.stream?.getTracks().forEach(track => track.stop());
    if (session.context && session.context.state !== "closed") void session.context.close().catch(() => {});
  }
  model?.lift(false);
  model?.dial(0);
  end.hidden = true;
  phone.setAttribute("aria-label", "Start a voice call");
  setStatus(message, "idle");
  words.textContent = "";
  official.hidden = true;
  official.removeAttribute("href");
  official.textContent = "";
  officialDetail.hidden = true;
  officialDetailHeading.textContent = "";
  officialDetailText.textContent = "";
}

async function call() {
  if (active) return;
  if (main.dataset.voiceConfigured === "false") {
    model?.lift(false);
    model?.dial(0);
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    setStatus("Microphone unavailable. Open the app on HTTPS or localhost.", "error");
    return;
  }
  const session = { abort: new AbortController(), sockets: new Set(), playing: new Set() };
  active = session;
  official.hidden = true;
  officialDetail.hidden = true;
  end.hidden = false;
  phone.setAttribute("aria-label", "Voice call in progress");
  model?.lift(true);
  setStatus("Connecting…", "connecting");
  try {
    session.context = new AudioContext({ sampleRate: 16000 });
    if (session.context.sampleRate !== 16000) throw new Error("This device could not start the call audio.");
    await session.context.resume();
    session.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (active !== session) {
      session.stream.getTracks().forEach(track => track.stop());
      return;
    }
    await session.context.audioWorklet.addModule("/static/call-pcm.js");
    session.recorder = new AudioWorkletNode(session.context, "call-pcm");
    session.recorder.addEventListener("processorerror", () => {
      if (active === session) hangUp("Microphone processing stopped. Tap the phone to reconnect.");
    });
    for (const track of session.stream.getAudioTracks()) {
      track.addEventListener("ended", () => {
        if (active === session) hangUp("Microphone disconnected. Check it and tap the phone to reconnect.");
      });
    }
    session.context.createMediaStreamSource(session.stream).connect(session.recorder);
    session.recorder.connect(session.context.destination);

    const [catalogue, started, speaker] = await Promise.all([
      api("/api/voice/catalogue", session).then(response => response.json()).catch(() => ({ tts: [] })),
      api("/api/conversation/start", session, {}),
      voiceSocket(session, "/api/voice/play").catch(() => null),
    ]);
    session.speaker = speaker;
    session.voices = catalogue.tts ?? [];
    const opening = await started.json();
    if (active !== session) return;
    session.conversation = opening;
    let voiceNotice = await speakLogged(session, opening.reply, opening.locale);

    let recognitionRetries = 0;
    let reminderPlayed = false;
    async function repeatQuestion(speechDetected) {
      const { hearing_notice, pending_reply, locale } = session.conversation;
      const text = [speechDetected ? hearing_notice : "", pending_reply].filter(Boolean).join(" ");
      if (!text) return;
      logCallEvent(session, "repeat_question", { text });
      voiceNotice = await speakLogged(session, text, locale);
    }
    while (active === session) {
      let heard;
      try {
        heard = await waitForAnswer(session, voiceNotice);
      } catch (error) {
        if (active !== session) break;
        logCallEvent(session, "recognition_missed", { detail: error.message.slice(0, 300) });
        session.listener?.close();
        session.listener = null;
        if (/unconfigured|busy|credits|authorization/i.test(error.message) || ++recognitionRetries > 2) {
          throw error;
        }
        voiceNotice = "Voice recognition reconnecting. Please try again.";
        continue;
      }
      if (active !== session) break;
      if (!/[\p{L}\p{N}]/u.test(heard?.transcript || "")) {
        const speechDetected = (heard?.voiced_ms ?? 0) >= 160;
        if (heard || (session.conversation.pending_reply && !reminderPlayed)) {
          logCallEvent(session, "recognition_missed", {
            detail: heard ? "empty transcript" : "silence", elapsed_ms: heard?.recognition_ms,
          });
        }
        if (!reminderPlayed && (speechDetected || (!heard && session.conversation.pending_reply))) {
          await repeatQuestion(speechDetected);
          reminderPlayed = true;
        } else if (speechDetected) {
          voiceNotice = session.conversation.hearing_notice;
        }
        continue;
      }
      recognitionRetries = 0;
      reminderPlayed = false;
      const turn = await api("/api/conversation/message", session, {
        transcript: heard.transcript.slice(0, 1000),
        detected_language: heard.language,
        recognition_ms: heard.recognition_ms,
        recognition_source: heard.type,
        state: session.conversation.state,
      });
      const response = await turn.json();
      if (active !== session) break;
      session.conversation = response;
      const detail = response.official_detail;
      if (detail?.text) {
        officialDetailHeading.textContent = detail.heading;
        officialDetailHeading.lang = detail.language || response.locale;
        officialDetailText.lang = detail.language || response.locale;
        officialDetailText.textContent = detail.text;
        officialDetail.open = true;
        officialDetail.hidden = false;
      } else {
        officialDetail.hidden = true;
      }
      const officialUrl = response.scheme?.official_url;
      if (typeof officialUrl === "string" && officialUrl.startsWith("https://")) {
        const action = detail?.url ?? (detail ? null : response.scheme.action_url || response.scheme.status_url);
        official.href = typeof action === "string" && action.startsWith("https://") ? action : officialUrl;
        const label = detail?.heading || (response.scheme.action_url ? "Apply" : response.scheme.status_url ? "Check status" : "Official details");
        official.textContent = response.scheme.title + " · " + label;
        official.hidden = false;
      } else {
        official.hidden = true;
      }
      if (response.caption_only) {
        words.textContent = response.reply;
        words.lang = "en";
        voiceNotice = "The reply is on screen. Audio is unavailable right now.";
        logCallEvent(session, "playback", { detail: "Reply translation unavailable" });
      } else {
        voiceNotice = await speakLogged(session, response.reply, response.locale);
      }
    }
  } catch (error) {
    if (active !== session) return;
    const label = error.name === "NotAllowedError" ? "Allow microphone access and tap to try again." :
      error.name === "NotFoundError" ? "No microphone found." : error.message;
    hangUp(label || "Call dropped. Tap to try again.");
  }
}

phone.addEventListener("click", () => { if (!model) void call(); });
end.addEventListener("click", () => hangUp());
window.addEventListener("pagehide", () => hangUp());
