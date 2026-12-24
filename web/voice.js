import { $, icon, button } from "./ui.js";
import { api } from "./api.js";

const recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const synth = window.speechSynthesis;
let player, current;

// Prefer an installed voice. Roman Hindi is often read more clearly by an Indian English voice.
export function silence() {
  if (!player) return;
  const old = player;
  player = null;
  synth.cancel();
  old.reset();
}
export function listen(text, language, toast) {
  const control = button(
    "Listen",
    () => {
      const stopping = player === control;
      silence();
      if (stopping) return;
      if (!synth || !window.SpeechSynthesisUtterance) return toast("Read aloud is unavailable here.");
      const line = new SpeechSynthesisUtterance(text.replace(/₹([\d,]+)/g, "$1 rupees"));
      line.lang = language === "hi" ? "hi-IN" : "en-IN";
      const voices = synth.getVoices().filter((v) => v.localService);
      const voice =
        voices.find((v) => v.lang === line.lang) ||
        voices.find((v) => v.lang === "en-IN") ||
        voices.find((v) => v.lang.startsWith("en"));
      if (voice) {
        line.voice = voice;
        line.lang = voice.lang;
      }
      player = control;
      control.replaceChildren(icon("CircleStop"), "Stop");
      line.onend = line.onerror = (e) => {
        if (player !== control) return;
        player = null;
        control.reset();
        if (e.type === "error") toast("Couldn’t read this reply. Check installed voices.");
      };
      synth.speak(line);
    },
    "listen",
    "Volume2",
  );
  control.reset = () => control.replaceChildren(icon("Volume2"), "Listen");
  return control;
}

function recording(stream) {
  return new Promise((resolve, reject) => {
    const recorder = new MediaRecorder(stream),
      chunks = [];
    recorder.ondataavailable = (e) => chunks.push(e.data);
    recorder.onerror = () => reject(new Error("Recording failed. Try typing instead."));
    recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType }));
    recorder.start();
    listening(() => {
      if (recorder.state === "recording") recorder.stop();
    });
  });
}
async function transcribe(lang) {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
  let blob;
  try {
    blob = await recording(stream);
  } finally {
    stream.getTracks().forEach((track) => track.stop());
    processing();
  }
  // decodeAudioData resamples the browser's compressed audio at the context rate.
  const decoder = new OfflineAudioContext(1, 16000, 16000);
  const audio = await decoder.decodeAudioData(await blob.arrayBuffer());
  const mono = audio.getChannelData(0);
  const raw = new DataView(new ArrayBuffer(mono.length * 2));
  mono.forEach((x, i) => raw.setInt16(i * 2, Math.round(Math.max(-1, Math.min(1, x)) * 32767), true));
  const result = await fetch("/api/voice/transcribe?lang=" + lang, {
    method: "POST",
    headers: { "X-Twiggy-Client": "web", "Content-Type": "application/octet-stream" },
    body: raw.buffer,
    signal: AbortSignal.timeout(45000),
  });
  const data = await result.json();
  if (!result.ok) throw new Error(data.detail || "Couldn’t transcribe this recording.");
  return data.text;
}
function browserTranscript(lang) {
  return new Promise((resolve, reject) => {
    const engine = new recognition();
    engine.lang = lang === "hi" ? "hi-IN" : "en-IN";
    let words = "";
    engine.onresult = (e) => {
      words = e.results[0][0].transcript;
    };
    engine.onerror = () =>
      reject(new Error("Browser voice failed. Check microphone access or type instead."));
    engine.onend = () => resolve(words);
    engine.start();
    listening(() => engine.stop());
  });
}
function hint(text) {
  $("voiceNote").hidden = !text;
  $("voiceNote").textContent = text;
}
function listening(stop) {
  current.stop = () => {
    processing();
    stop();
  };
  current.timer = setTimeout(current.stop, 15000);
  $("mic").disabled = false;
  $("mic").setAttribute("aria-label", "Stop recording");
  $("mic").replaceChildren(icon("CircleStop"));
  hint("Listening · Tap stop when finished · 15s max");
}
function processing() {
  clearTimeout(current.timer);
  current.stop = null;
  $("mic").disabled = true;
  $("mic").replaceChildren(icon("LoaderCircle", "spin"));
  hint("Writing your draft…");
}
export function setupVoice(run, ensure) {
  const mic = $("mic"),
    draft = $("prompt");
  $("language").onchange = () => {
    draft.placeholder =
      $("language").value === "hi"
        ? "Try “Kuch teekha veg ₹300 ke andar dikhao”"
        : "Try “Something spicy under ₹300 in 30 minutes”";
  };
  mic.onclick = () => {
    if (current) return current.stop?.();
    run(async () => {
      silence();
      const lang = $("language").value === "hi" ? "hi" : "en";
      const local =
        (await api("voice")).local &&
        navigator.mediaDevices?.getUserMedia &&
        window.MediaRecorder &&
        window.OfflineAudioContext;
      if (!local && !recognition)
        throw new Error("Voice unavailable. Use a supported browser on localhost or HTTPS.");
      if (
        !local &&
        !window.confirm(
          "Server transcription is unavailable. Browser recognition may send audio to its provider. Continue?",
        )
      )
        return;
      if (local) await ensure();
      current = {};
      mic.disabled = draft.readOnly = $("language").disabled = true;
      hint(
        local
          ? "Allow microphone access · Processed on this server"
          : "Waiting for browser recognition…",
      );
      try {
        const words = (await (local ? transcribe(lang) : browserTranscript(lang))).trim();
        if (!words) throw new Error("No speech detected. Try again.");
        const next = (draft.value + " " + words).trim();
        if (next.length > 600)
          throw new Error("That draft is over 600 characters. Try a shorter message.");
        draft.value = next;
        draft.dispatchEvent(new Event("input"));
      } finally {
        clearTimeout(current.timer);
        current = null;
        mic.disabled = draft.readOnly = $("language").disabled = false;
        mic.replaceChildren(icon("Mic"));
        mic.setAttribute("aria-label", "Dictate message");
        hint("");
        draft.focus();
      }
      hint("Review the transcript, especially allergies and numbers. Send when ready.");
    });
  };
  window.addEventListener("pagehide", () => {
    current?.stop?.();
    silence();
  });
}
