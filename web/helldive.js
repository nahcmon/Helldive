const $ = (id) => document.getElementById(id);
let socket, ready = false, sharing = false, busy = false, current, frameURL;
let markerTimer, approvalTimer, markerPoint;
let audio, audioAt = 0, playback = new Set(), audioRemainder = new Uint8Array();
let micStream, micNode, micOpening = 0, speaking = false, quiet = 0, duration = 0, lead = [], onset = 0;
let suppressMicUntil = 0;
let mode = "idle", activeTab = "activity", ribbonTimer, acting = false;
const native = new URLSearchParams(location.search).has("dock");

const form = $("form");
const prompt = $("prompt");
const hands = $("hands-free");
const speaker = $("speak");

async function allowInput() {
  if (native) await window.pywebview?.api?.allow_input();
}

function syncNative() {
  if (native) window.pywebview?.api?.layout(mode, Math.round($("panel").getBoundingClientRect().height));
}

function syncPreview() {
  const preview = mode === "details" && activeTab === "controls" && sharing;
  $("preview").hidden = !preview;
  send({ type: "preview", enabled: preview });
  if (!preview && frameURL) {
    URL.revokeObjectURL(frameURL);
    frameURL = null;
    $("frame").removeAttribute("src");
  }
}

function setMode(next, focus = false) {
  if (mode !== next) {
    mode = next;
    document.documentElement.dataset.mode = mode;
    $("orb").setAttribute("aria-expanded", String(mode === "compose" || mode === "details"));
    $("panel-toggle").setAttribute("aria-expanded", String(mode === "details"));
    syncNative();
    syncPreview();
  }
  if (focus) prompt.focus();
}

function showTab(tab) {
  activeTab = tab;
  for (const [id, name] of [["activity-tab", "activity"], ["controls-tab", "controls"]]) {
    const active = name === tab;
    $(id).classList.toggle("selected", active);
    $(id).setAttribute("aria-pressed", String(active));
    $(name).hidden = !active;
  }
  syncPreview();
}

function ribbon(text, linger = 0) {
  clearTimeout(ribbonTimer);
  $("ribbon-text").textContent = text;
  if (mode === "idle" || mode === "activity") setMode("activity");
  if (linger) ribbonTimer = setTimeout(() => {
    if (!busy && !speaking && !acting && mode === "activity") setMode("idle");
  }, linger);
}

function engaged() {
  $("orb").dataset.engaged = String(sharing || Boolean(micStream) || busy || acting);
}

function send(event) {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify(event));
  return true;
}

function addMessage(text, kind) {
  $("welcome").hidden = true;
  const element = document.createElement("div");
  element.className = `message ${kind}`;
  element.textContent = text;
  $("messages").append(element);
  scrollMessages();
  return element;
}

function scrollMessages() {
  const content = $("content");
  content.scrollTop = content.scrollHeight;
}

function setShare(active) {
  sharing = active;
  $("share").setAttribute("aria-pressed", String(active));
  $("share").setAttribute("aria-label", active ? "Stop sharing" : "Share screen");
  $("share").title = active ? "Stop sharing" : "Share screen";
  $("vision").hidden = !active;
  $("screens").disabled = active;
  syncPreview();
  engaged();
  if (!active) {
    markerPoint = null;
    $("marker").hidden = true;
    $("frame").removeAttribute("src");
    if (frameURL) URL.revokeObjectURL(frameURL);
    frameURL = null;
  }
}

function clearAction() {
  clearTimeout(approvalTimer);
  $("approval").replaceChildren();
  $("approval").hidden = true;
}

function showAction(event) {
  clearAction();
  const pane = $("approval");
  const title = document.createElement("strong");
  const names = { open_app: "Open app", type_text: "Type text", click: "Click", key: "Press key", scroll: "Scroll",
    run_click_test: "Run the five-second click test" };
  title.textContent = names[event.name] || event.title;
  const details = document.createElement("p");
  const { app, text, key, x, y, lines } = event.args;
  const atPoint = x === undefined ? "" : `${lines ? `${Math.abs(lines)} lines ${lines > 0 ? "up" : "down"} at ` : ""}${x / 10}%, ${y / 10}%`;
  details.textContent = [app || text || key || atPoint, event.target?.title].filter(Boolean).join("\n");
  if (x !== undefined) markPoint(x, y, Math.min(event.lifetime, 50) * 1000);
  const approve = document.createElement("button");
  approve.className = "button accent";
  approve.textContent = "Apply";
  approve.setAttribute("aria-label", "Apply action");
  const skip = document.createElement("button");
  skip.className = "button";
  skip.textContent = "Dismiss";
  for (const [button, allow] of [[approve, true], [skip, false]]) {
    button.addEventListener("click", async () => {
      approve.disabled = skip.disabled = true;
      if (allow) await allowInput();
      send({ type: "approve", id: event.id, allow });
    });
  }
  pane.append(title, details, approve, skip);
  pane.hidden = false;
  showTab("activity");
  setMode("details");
  approvalTimer = setTimeout(clearAction, event.lifetime * 1000);
}

function placeMarker() {
  if (!markerPoint || !sharing) return;
  const image = $("frame");
  if (!image.naturalWidth) return;
  const scale = Math.min(image.clientWidth / image.naturalWidth, image.clientHeight / image.naturalHeight);
  const w = image.naturalWidth * scale, h = image.naturalHeight * scale;
  $("marker").style.left = `${(image.clientWidth - w) / 2 + w * markerPoint.x / 1000}px`;
  $("marker").style.top = `${(image.clientHeight - h) / 2 + h * markerPoint.y / 1000}px`;
  $("marker").hidden = false;
}

function markPoint(x, y, ms = 3500) {
  markerPoint = { x, y };
  placeMarker();
  clearTimeout(markerTimer);
  markerTimer = setTimeout(() => {
    markerPoint = null;
    $("marker").hidden = true;
  }, ms);
}

function onEvent(event) {
  switch (event.type) {
    case "sharing": setShare(event.active); break;
    case "target": {
      const quick = new Set(["notepad.exe", "calculatorapp.exe", "calculator.exe", "mspaint.exe", "paintapp.exe"]);
      $("target").value = event.window?.id || "";
      $("auto").checked = event.auto;
      $("auto").disabled = !quick.has(event.window?.app);
      break;
    }
    case "voice_partial":
      $("voice-indicator").textContent = event.text;
      $("voice-indicator").hidden = !event.text;
      if (event.text && mode === "activity") ribbon(event.text);
      break;
    case "early_action":
      if (mode === "activity" || mode === "idle") ribbon(event.text);
      break;
    case "voice_interrupted":
      stopPlayback();
      clearAction();
      if (mode === "activity" || mode === "idle") ribbon("Paused · Listening…");
      break;
    case "voice_text":
      addMessage(event.text, "user");
      $("voice-indicator").textContent = hands.checked ? "Listening for speech" : "";
      $("voice-indicator").hidden = !hands.checked;
      if (mode === "activity") ribbon(event.text);
      break;
    case "voice_timing":
      $("first").title = `Last voice transcript: ${event.ms} ms after the end of speech`;
      break;
    case "turn":
      busy = true;
      current = addMessage("Working…", "assistant thinking");
      if (mode === "idle") ribbon("Working…");
      engaged();
      break;
    case "first": $("first").textContent = `${event.ms} ms`; break;
    case "delta":
      if (!current) current = addMessage("", "assistant");
      if (current.classList.contains("thinking")) {
        current.classList.remove("thinking");
        current.textContent = "";
      }
      current.textContent += event.text;
      scrollMessages();
      break;
    case "metrics":
      $("decode").textContent = event.decode > 0 ? `${event.decode.toFixed(0)} tok/s` : "—";
      $("decode").title = `Prefill ${Math.round(event.prompt || 0)} ms · Turn ${event.total} ms`;
      break;
    case "review":
      $("auto").parentElement.title = `${event.decision} · ${event.ms.toFixed(3)} ms`;
      break;
    case "action_started": acting = true; engaged(); break;
    case "action_finished": acting = false; engaged(); break;
    case "scene":
      $("first").title += ` · ${event.count} earlier screen observation(s), newest ${event.age} ms ago`;
      break;
    case "action": showAction(event); break;
    case "action_clear": clearAction(); break;
    case "mark": markPoint(event.x, event.y); break;
    case "notice":
      addMessage(event.text, event.error ? "error" : "result");
      if (mode === "activity" || mode === "idle") ribbon(event.text, event.error ? 9000 : 6800);
      if (event.refresh) setTimeout(loadSources, 400);
      break;
    case "done":
      busy = false;
      if (current?.classList.contains("thinking")) current.remove();
      else if (current?.textContent && mode === "activity") ribbon(current.textContent, 8800);
      current = null;
      engaged();
      break;
    case "halted":
      clearAction();
      markerPoint = null;
      $("marker").hidden = true;
      stopPlayback();
      if (current?.classList.contains("thinking")) current.remove();
      current = null;
      busy = false;
      acting = false;
      setShare(event.sharing);
      if (event.all) {
        hands.checked = false;
        closeMic(false);
        $("voice-indicator").hidden = true;
        setMode("idle");
      }
      engaged();
      break;
    case "reset":
      $("messages").replaceChildren();
      $("welcome").hidden = false;
      break;
    case "audio_start": audioRemainder = new Uint8Array(); audioAt = 0; break;
    case "audio_end": audioRemainder = new Uint8Array(); break;
  }
}

function connect() {
  socket = new WebSocket(`ws://${location.host}/session`);
  socket.binaryType = "arraybuffer";
  socket.onopen = () => {
    $("send").disabled = !ready;
    syncPreview();
    send({ type: "live_actions", enabled: $("live-actions").checked });
  };
  socket.onmessage = ({ data }) => {
    if (typeof data === "string") {
      onEvent(JSON.parse(data));
      return;
    }
    const bytes = new Uint8Array(data);
    if (bytes[0] === 1 && sharing && mode === "details" && activeTab === "controls") {
      const next = URL.createObjectURL(new Blob([bytes.subarray(1)], { type: "image/jpeg" }));
      if (frameURL) URL.revokeObjectURL(frameURL);
      frameURL = next;
      $("frame").src = next;
    }
    if (bytes[0] === 2 && speaker.checked) playPCM(bytes.subarray(1));
  };
  socket.onclose = () => {
    $("send").disabled = true;
    setShare(false);
    clearAction();
    stopPlayback();
    closeMic(false);
    hands.checked = false;
    busy = false;
    setTimeout(connect, 1500);
  };
}

async function status() {
  try {
    const response = await fetch("/api/status");
    const engine = await response.json();
    ready = engine.ready;
    $("send").disabled = !ready || socket?.readyState !== WebSocket.OPEN;
    $("engine-status").textContent = ready ? "Ready" : engine.error ? "Unavailable" : "Starting…";
    $("engine-status").title = engine.error || "";
    $("engine-dot").className = ready ? "ready" : engine.error ? "error" : "";
    $("weights").textContent = engine.weights ? `· ${engine.weights}` : "";
    $("memory").textContent = engine.gpu ? `${(engine.gpu.used / 1024).toFixed(1)} / ${(engine.gpu.total / 1024).toFixed(0)} GiB` : "—";
  } catch {
    ready = false;
    $("send").disabled = true;
    $("engine-status").textContent = "Disconnected";
    $("engine-dot").className = "";
  }
}

async function loadSources() {
  try {
    const response = await fetch("/api/sources");
    const { screens, windows } = await response.json();
    const previousScreen = $("screens").value;
    const previousTarget = $("target").value;
    $("screens").replaceChildren(...screens.map((screen) => new Option(screen.label, screen.id)));
    if (screens.some((screen) => screen.id === previousScreen)) $("screens").value = previousScreen;
    if (!screens.length) $("screens").add(new Option("No monitors detected", ""));
    $("target").replaceChildren(new Option("Choose window", ""), ...windows.map((w) => new Option(w.title, w.id)));
    if (windows.some((w) => w.id === previousTarget)) $("target").value = previousTarget;
    else if (previousTarget) send({ type: "target", id: null });
  } catch {
    addMessage("Unable to read the desktop sources.", "error");
  }
}

function share() {
  if (sharing) return send({ type: "share", monitor: null });
  const monitor = $("screens").value;
  if (!monitor) {
    addMessage("No screen is available to share.", "error");
    return false;
  }
  return send({ type: "share", monitor });
}

async function ask(text) {
  if (!ready) {
    addMessage("The local engine is still starting or unavailable.", "error");
    return;
  }
  if ($("auto").checked) await allowInput();
  if (!send({ type: "ask", text, speak: speaker.checked })) {
    addMessage("Waiting for the local session to connect.", "error");
    return;
  }
  stopPlayback();
  clearAction();
  addMessage(text, "user");
  prompt.value = "";
  if (mode !== "details") setMode("activity");
  ribbon(text);
}

async function soundContext() {
  audio ??= new AudioContext();
  await audio.resume();
  return audio;
}

function stopPlayback() {
  for (const source of playback) source.stop();
  playback.clear();
  audioAt = 0;
  audioRemainder = new Uint8Array();
  suppressMicUntil = 0;
}

function playPCM(block) {
  if (!audio || !block.length) return;
  const bytes = new Uint8Array(audioRemainder.length + block.length);
  bytes.set(audioRemainder);
  bytes.set(block, audioRemainder.length);
  const length = bytes.length - (bytes.length % 2);
  audioRemainder = bytes.slice(length);
  if (!length) return;
  const samples = new DataView(bytes.buffer, 0, length);
  const buffer = audio.createBuffer(1, length / 2, 24000);
  const mono = buffer.getChannelData(0);
  for (let i = 0; i < mono.length; i++) mono[i] = samples.getInt16(i * 2, true) / 32768;
  const source = audio.createBufferSource();
  source.buffer = buffer;
  source.connect(audio.destination);
  const begin = Math.max(audio.currentTime + 0.035, audioAt);
  audioAt = begin + buffer.duration;
  suppressMicUntil = performance.now() + (audioAt - audio.currentTime) * 1000 + 230;
  playback.add(source);
  source.onended = () => playback.delete(source);
  source.start(begin);
}

function sendPCM(pcm) {
  if (socket?.readyState !== WebSocket.OPEN || socket.bufferedAmount > 192_000) {
    closeMic(false);
    addMessage("Microphone connection interrupted.", "error");
    return;
  }
  const data = new Uint8Array(1 + pcm.byteLength);
  data[0] = 3;
  data.set(new Uint8Array(pcm), 1);
  socket.send(data);
}

function beginVoice() {
  if (!send({ type: "voice_start", speak: speaker.checked, language: $("speech-language").value })) return false;
  stopPlayback();
  speaking = true;
  quiet = duration = onset = 0;
  $("voice-indicator").textContent = "Listening…";
  $("voice-indicator").hidden = false;
  if (mode !== "details") setMode("activity");
  ribbon("Listening…");
  return true;
}

function finishVoice(commit) {
  if (!speaking) return;
  speaking = false;
  send({ type: commit ? "voice_end" : "voice_cancel" });
  $("voice-indicator").textContent = commit ? "Transcribing…" : hands.checked ? "Listening for speech" : "";
  $("voice-indicator").hidden = !(commit || hands.checked);
  if (commit && mode === "activity") ribbon("Transcribing…");
}

function onMic({ data: { pcm, rms } }) {
  if (!micStream) return;
  if (hands.checked) {
    if (!speaking) {
      lead.push(pcm);
      if (lead.length > 3) lead.shift();
      const playing = performance.now() < suppressMicUntil;
      onset = rms >= (playing ? .035 : .018) ? onset + 1 : 0;
      if (onset < (playing ? 2 : 1) || !ready || !beginVoice()) return;
      for (const chunk of lead) sendPCM(chunk);
      lead = [];
      return;
    }
    quiet = rms < .013 ? quiet + 1 : 0;
    if (quiet >= 7 && duration > 4) {
      finishVoice(true);
      return;
    }
  }
  if (speaking) {
    sendPCM(pcm);
    if (++duration >= 220) {
      if (hands.checked) finishVoice(true);
      else closeMic(true);
    }
  }
}

async function openMic() {
  if (!ready || !navigator.mediaDevices?.getUserMedia) {
    throw new Error("Microphone needs a ready local engine and a supported browser.");
  }
  const generation = ++micOpening;
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  if (generation !== micOpening) {
    stream.getTracks().forEach((track) => track.stop());
    return false;
  }
  micStream = stream;
  try {
    const context = await soundContext();
    await context.audioWorklet.addModule("/assets/audio-worklet.js");
    if (generation !== micOpening) return false;
    micNode = new AudioWorkletNode(context, "helldive-mic", { numberOfOutputs: 0 });
    micNode.port.onmessage = onMic;
    context.createMediaStreamSource(stream).connect(micNode);
    $("mic").setAttribute("aria-pressed", "true");
    $("mic").setAttribute("aria-label", "Finish speaking");
    engaged();
    return true;
  } catch (error) {
    closeMic(false);
    throw error;
  }
}

function closeMic(commit) {
  micOpening++;
  finishVoice(commit && duration >= 2);
  micStream?.getTracks().forEach((track) => track.stop());
  micStream = null;
  micNode?.port.close();
  micNode?.disconnect();
  micNode = null;
  lead = [];
  onset = 0;
  $("mic").setAttribute("aria-pressed", "false");
  $("mic").setAttribute("aria-label", "Start speaking");
  engaged();
}

function stop(all = false) {
  if (all) hands.checked = false;
  closeMic(false);
  stopPlayback();
  send({ type: "stop", all });
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (prompt.value.trim()) ask(prompt.value.trim());
});
prompt.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    form.requestSubmit();
  }
});
$("share").addEventListener("click", share);
$("orb").addEventListener("click", () => {
  if (mode === "compose" || mode === "details") setMode(busy || speaking ? "activity" : "idle");
  else setMode("compose", true);
});
$("ribbon-detail").addEventListener("click", () => { showTab("activity"); setMode("details"); });
$("panel-toggle").addEventListener("click", () => setMode(mode === "details" ? "compose" : "details"));
$("panel-close").addEventListener("click", () => setMode("compose", true));
$("activity-tab").addEventListener("click", () => showTab("activity"));
$("controls-tab").addEventListener("click", () => showTab("controls"));
$("refresh").addEventListener("click", loadSources);
$("live-actions").addEventListener("change", (event) => send({ type: "live_actions", enabled: event.target.checked }));
$("target").addEventListener("change", (event) => send({ type: "target", id: event.target.value }));
$("auto").addEventListener("change", (event) => send({ type: "auto", enabled: event.target.checked }));
$("reset").addEventListener("click", () => { stop(); send({ type: "reset" }); });
$("stop").addEventListener("click", () => stop(true));
$("ribbon-stop").addEventListener("click", () => stop(true));
$("mic").addEventListener("click", async () => {
  if (hands.checked && micStream) {
    hands.checked = false;
    closeMic(speaking);
    return;
  }
  if (micStream) {
    closeMic(true);
    return;
  }
  try {
    if (await openMic()) beginVoice();
  } catch (error) {
    addMessage(error.message, "error");
  }
});
hands.addEventListener("change", async () => {
  closeMic(false);
  if (!hands.checked) {
    $("voice-indicator").textContent = "";
    $("voice-indicator").hidden = true;
    return;
  }
  try {
    if (await openMic()) {
      $("voice-indicator").textContent = "Listening for speech";
      $("voice-indicator").hidden = false;
    }
  } catch (error) {
    hands.checked = false;
    addMessage(error.message, "error");
  }
});
speaker.addEventListener("change", async () => {
  if (!speaker.checked) { stopPlayback(); send({type: "speak", enabled: false}); return; }
  try { await soundContext(); }
  catch (error) { speaker.checked = false; addMessage(error.message, "error"); }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if (busy || speaking || acting || playback.size) stop();
    else setMode("idle");
  }
});
$("frame").addEventListener("load", placeMarker);
window.addEventListener("resize", placeMarker);
window.addEventListener("pagehide", () => { closeMic(false); socket?.close(); });
if (native) {
  document.body.classList.add("native");
  window.helldiveFocus = () => setMode(mode === "compose" ? "idle" : "compose", mode !== "compose");
  window.helldiveStop = () => stop(true);
  window.addEventListener("pywebviewready", syncNative);
  new ResizeObserver(syncNative).observe($("panel"));
}
connect();
loadSources();
status();
setInterval(status, 2000);
