// Camera Monitor: a grid of live camera tiles.
//
// /ws/status pushes the state of every camera each second, and stream events as they
// happen. Each visible tile opens /ws/cameras/{id}/stream at its own frame rate and draws
// the images it receives: a 12-byte header (seq: uint32, timestamp: float64 ms) + JPEG.
"use strict";

const FPS_CHOICES = [1, 2, 5, 10, 15, 20, 25, 30];
const LAYOUTS = [1, 4, 9, 16, 36];
const STATE_LABELS = {
  connected: "Connected",
  connecting: "Connecting",
  reconnecting: "Reconnecting",
  disconnected: "Disconnected",
  stopped: "Stopped",
};
const HEADER_BYTES = 12;
const RATE_WINDOW_MS = 2000;
const MAX_EVENTS = 100;
const CLOSE_NOT_FOUND = 4404;

const wsBase = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`;
const $ = (selector) => document.querySelector(selector);

const ui = {
  cameras: [], // enabled cameras, from the last status message
  names: new Map(), // camera id -> name, for the event log
  tiles: new Map(), // camera id -> Tile, for the cameras on the current page
  layout: LAYOUTS.includes(Number(stored("layout"))) ? Number(stored("layout")) : 4,
  page: 0,
  clockSamples: [], // server clock minus browser clock, ms
  eventsLoaded: false,
};

function stored(key, fallback = null) {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback; // storage blocked: settings last for this page only
  }
}

function store(key, value) {
  try {
    localStorage.setItem(key, String(value));
  } catch {
    // storage blocked
  }
}

// Server clock minus browser clock. A sample (server time - arrival time) is the offset minus
// the network delay, so the largest recent sample is the best estimate.
function clockOffset() {
  return ui.clockSamples.length ? Math.max(...ui.clockSamples) : 0;
}

function duration(seconds) {
  if (seconds == null) return "–";
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const two = (n) => String(n).padStart(2, "0");
  const minutesSeconds = `${two(Math.floor((total % 3600) / 60))}:${two(total % 60)}`;
  return hours ? `${hours}:${minutesSeconds}` : minutesSeconds;
}

class Tile {
  constructor(camera) {
    this.id = camera.id;
    this.el = $("#tile-template").content.firstElementChild.cloneNode(true);
    this.canvas = this.el.querySelector("canvas");
    this.context = this.canvas.getContext("2d");
    this.fpsSelect = this.el.querySelector(".fps");
    this.fps = Number(stored(`fps:${camera.id}`, Math.min(10, camera.fps)));
    this.maxFps = null;
    this.arrivals = []; // arrival times of recent images, for the measured FPS
    this.latency = null; // ms from leaving ffmpeg to drawn on screen, smoothed
    this.pending = null; // newest image not drawn yet
    this.drawing = false;
    this.closed = false;
    this.fpsSelect.addEventListener("change", () => this.setFps(Number(this.fpsSelect.value)));
    this.el.querySelector(".full").addEventListener("click", () => this.toggleFull());
    this.el.addEventListener("dblclick", (event) => {
      if (!event.target.closest("select, button")) this.toggleFull();
    });
    this.connect();
  }

  // This camera on the whole screen; the same button, a double-click or Escape leaves it.
  // Without the Fullscreen API for elements (iPhone) or its permission (an iframe), the tile
  // covers the window instead.
  toggleFull() {
    if (document.fullscreenElement === this.el) {
      document.exitFullscreen();
    } else if (this.el.classList.contains("expanded")) {
      this.el.classList.remove("expanded");
    } else if (this.el.requestFullscreen) {
      this.el.requestFullscreen().catch(() => this.el.classList.add("expanded"));
    } else {
      this.el.classList.add("expanded");
    }
  }

  connect() {
    const ws = new WebSocket(`${wsBase}/ws/cameras/${this.id}/stream?fps=${this.fps}`);
    ws.binaryType = "arraybuffer";
    ws.onmessage = (event) => this.receive(event.data);
    ws.onclose = (event) => {
      if (!this.closed && event.code !== CLOSE_NOT_FOUND) {
        this.retry = setTimeout(() => this.connect(), 1000);
      }
    };
    this.ws = ws;
  }

  setFps(fps) {
    this.fps = fps;
    store(`fps:${this.id}`, fps);
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ fps }));
  }

  receive(buffer) {
    const header = new DataView(buffer, 0, HEADER_BYTES);
    this.pending = {
      ts: header.getFloat64(4, true),
      jpeg: new Blob([new Uint8Array(buffer, HEADER_BYTES)], { type: "image/jpeg" }),
    };
    this.arrivals.push(performance.now());
    this.measuredFps(); // also trims the arrival list
    if (!this.drawing) this.draw();
  }

  // Decode off the main thread and always draw the newest image: a busy browser skips
  // images instead of falling behind.
  async draw() {
    this.drawing = true;
    while (this.pending && !this.closed) {
      const frame = this.pending;
      this.pending = null;
      try {
        const bitmap = await createImageBitmap(frame.jpeg);
        if (this.canvas.width !== bitmap.width || this.canvas.height !== bitmap.height) {
          this.canvas.width = bitmap.width;
          this.canvas.height = bitmap.height;
        }
        this.context.drawImage(bitmap, 0, 0);
        bitmap.close();
        const latency = Date.now() + clockOffset() - frame.ts;
        this.latency = this.latency === null ? latency : 0.8 * this.latency + 0.2 * latency;
      } catch (error) {
        console.warn(`camera ${this.id}: image not decoded`, error);
      }
    }
    this.drawing = false;
  }

  measuredFps() {
    const since = performance.now() - RATE_WINDOW_MS;
    while (this.arrivals.length && this.arrivals[0] < since) this.arrivals.shift();
    return this.arrivals.length / (RATE_WINDOW_MS / 1000);
  }

  // The server never sends more than the camera's processing rate: offer up to that.
  setChoices(maxFps) {
    if (maxFps === this.maxFps) return;
    this.maxFps = maxFps;
    const choices = [...new Set([...FPS_CHOICES.filter((fps) => fps < maxFps), maxFps])];
    this.fpsSelect.replaceChildren(...choices.map((fps) => new Option(`${fps} fps`, fps)));
    if (!choices.includes(this.fps)) {
      this.setFps(choices.filter((fps) => fps <= this.fps).pop() ?? choices[0]);
    }
    this.fpsSelect.value = String(this.fps);
  }

  update(camera) {
    const status = camera.status ?? { state: "connecting", reconnect_count: 0 };
    this.el.dataset.state = status.state;
    this.el.querySelector(".name").textContent = camera.name;
    this.el.querySelector(".badge").textContent = STATE_LABELS[status.state] ?? status.state;
    this.setChoices(camera.fps);
    const receiving = this.measuredFps() > 0; // no image lately: the last latency is stale
    const stats = [
      `in ${(status.ingest_fps ?? 0).toFixed(1)} fps`,
      `out ${this.measuredFps().toFixed(1)} fps`,
      receiving && this.latency !== null ? `${Math.max(0, Math.round(this.latency))} ms` : "– ms",
      `up ${duration(status.uptime_s)}`,
      `↻ ${status.reconnect_count}`,
    ];
    if (status.process) stats.push(`cpu ${Math.round(status.process.cpu_percent)}%`);
    this.el.querySelector(".stats").textContent = stats.join(" · ");
    this.el.querySelector(".problem").textContent = problem(status);
  }

  close() {
    this.closed = true;
    clearTimeout(this.retry);
    this.ws.close();
    this.el.remove();
  }
}

function problem(status) {
  if (status.state === "connected") return "";
  const parts = status.last_error ? [status.last_error] : [];
  if (status.state === "disconnected" && status.next_retry_at) {
    const wait = (Date.parse(status.next_retry_at) - Date.now() - clockOffset()) / 1000;
    parts.push(`retry in ${Math.max(0, Math.ceil(wait))} s`);
  } else if (status.state === "reconnecting") {
    parts.push("reconnecting…");
  } else if (status.state === "connecting") {
    parts.push("connecting…");
  }
  return parts.join(" · ");
}

function renderGrid() {
  const pageCount = Math.max(1, Math.ceil(ui.cameras.length / ui.layout));
  ui.page = Math.min(ui.page, pageCount - 1);
  const first = ui.page * ui.layout;
  const visible = document.hidden ? [] : ui.cameras.slice(first, first + ui.layout);
  const wanted = new Set(visible.map((camera) => camera.id));
  for (const [id, tile] of ui.tiles) {
    if (!wanted.has(id)) {
      tile.close(); // no stream for a camera nobody sees
      ui.tiles.delete(id);
    }
  }
  for (const camera of visible) {
    if (!ui.tiles.has(camera.id)) ui.tiles.set(camera.id, new Tile(camera));
    ui.tiles.get(camera.id).update(camera);
  }
  const grid = $("#grid");
  const order = visible.map((camera) => ui.tiles.get(camera.id).el);
  if (order.length !== grid.children.length || order.some((el, i) => grid.children[i] !== el)) {
    grid.replaceChildren(...order);
  }
  grid.style.setProperty("--columns", Math.sqrt(ui.layout));
  $("#page").textContent = `${ui.page + 1} / ${pageCount}`;
  $("#prev").disabled = ui.page === 0;
  $("#next").disabled = ui.page >= pageCount - 1;
  $("#empty").hidden = ui.cameras.length > 0;
}

function element(tag, className, ...children) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  el.append(...children);
  return el;
}

function renderSummary(cameras) {
  const counts = { connected: 0, reconnecting: 0, disconnected: 0 };
  for (const camera of cameras) {
    const state = camera.status?.state ?? "connecting";
    if (state === "connected" || state === "disconnected") counts[state] += 1;
    else counts.reconnecting += 1; // connecting or reconnecting
  }
  $("#summary").replaceChildren(
    ...Object.entries(counts).map(([state, n]) =>
      element("span", `dot ${state}`, element("b", null, String(n)), ` ${state}`),
    ),
  );
}

function renderMetrics(system) {
  const gib = (bytes) => (bytes / 2 ** 30).toFixed(1);
  const items = [
    ["CPU", `${system.host.cpu_percent.toFixed(0)}%`, ` of ${system.host.cpu_count} threads`],
    ["Backend", `${system.backend.cpu_percent.toFixed(0)}%`,
      ` of a core, ${system.backend.ffmpeg_processes} ffmpeg`],
    ["RAM", `${gib(system.host.memory_used_bytes)} / ${gib(system.host.memory_total_bytes)}`,
      " GiB"],
  ];
  if (system.container.memory_used_bytes != null) {
    items.push(["Container", `${Math.round(system.container.memory_used_bytes / 2 ** 20)}`, " MiB"]);
  }
  items.push(["GPU", system.gpu.available ? system.gpu.detail : "not used", ""]);
  $("#metrics").replaceChildren(
    ...items.map(([label, value, unit]) =>
      element("span", null, `${label} `, element("b", null, value), unit),
    ),
  );
}

function onStatus(message) {
  ui.clockSamples.push(message.server_time - Date.now());
  if (ui.clockSamples.length > 60) ui.clockSamples.shift();
  for (const camera of message.cameras) ui.names.set(camera.id, camera.name);
  ui.cameras = message.cameras.filter((camera) => camera.enabled);
  renderSummary(ui.cameras);
  renderMetrics(message.system);
  renderGrid();
  if (!ui.eventsLoaded) {
    ui.eventsLoaded = true; // after the names are known
    loadEvents();
  }
}

async function loadEvents() {
  try {
    const response = await fetch("/api/events?limit=50");
    const events = await response.json();
    for (const event of events.reverse()) addEvent(event, false); // oldest first
  } catch (error) {
    console.warn("event log not loaded", error);
  }
}

function addEvent(event, live) {
  const name =
    ui.names.get(event.camera_id) ?? event.data?.name ?? (event.camera_id ? `#${event.camera_id}` : "");
  const time = element("time", null, new Date(event.ts).toLocaleTimeString());
  time.dateTime = event.ts;
  const list = $("#event-list");
  list.prepend(element("li", event.severity, time, element("span", "camera", name), event.message));
  while (list.children.length > MAX_EVENTS) list.lastElementChild.remove();

  const recovered = event.type === "STREAM_UP" && event.data?.downtime_s != null;
  if (live && (event.severity !== "info" || recovered)) {
    toast(name, recovered ? "back online" : event.message, event.severity);
  }
}

// One toast per message: when a whole server goes down, eight cameras report the same
// failure at once, and that should read as one alert, not eight.
const openToasts = new Map(); // severity + message -> { el, names, timer }

function toast(name, message, severity) {
  const key = `${severity}|${message}`;
  let entry = openToasts.get(key);
  if (!entry) {
    entry = { el: element("div", `toast ${severity}`), names: [] };
    openToasts.set(key, entry);
    $("#toasts").append(entry.el);
  }
  entry.names.push(name);
  const shown = entry.names.slice(0, 3).join(", ");
  const more = entry.names.length > 3 ? ` and ${entry.names.length - 3} more` : "";
  entry.el.textContent = `${shown}${more}: ${message}`;
  clearTimeout(entry.timer);
  entry.timer = setTimeout(() => {
    entry.el.remove();
    openToasts.delete(key);
  }, 6000);
}

function connectStatus() {
  const ws = new WebSocket(`${wsBase}/ws/status`);
  ws.onopen = () => {
    $("#offline").hidden = true;
  };
  ws.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "status") onStatus(message);
    else if (message.type === "event") addEvent(message.event, true);
  };
  ws.onclose = () => {
    $("#offline").hidden = false;
    setTimeout(connectStatus, 1000);
  };
}

// --- camera management (the REST API behind a small table) ---------------------------

const SIZES = [[320, 180], [640, 360], [960, 540], [1280, 720], [1920, 1080]];

async function api(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const text = Array.isArray(detail) // a 422 lists the invalid fields
      ? detail.map((d) => `${d.loc.slice(1).join(".")}: ${d.msg}`).join("; ")
      : detail;
    throw new Error(text || `${response.status} ${response.statusText}`);
  }
  return response.status === 204 ? null : response.json();
}

function input(name, value, attributes = {}) {
  const el = Object.assign(document.createElement("input"), { name, ...attributes });
  if (attributes.type === "checkbox") el.checked = value;
  else el.value = value ?? "";
  return el;
}

function sizeSelect(width = 640, height = 360) {
  const select = element("select", "size");
  const sizes = SIZES.some(([w, h]) => w === width && h === height)
    ? SIZES : [...SIZES, [width, height]];
  select.append(...sizes.map(([w, h]) => new Option(`${w} × ${h}`, `${w}x${h}`)));
  select.value = `${width}x${height}`;
  return select;
}

function readSize(select) {
  const [width, height] = select.value.split("x").map(Number);
  return { width, height };
}

// The API masks passwords (user:***@host). Such a URL is not put in the field, or saving an
// edited path would store "***" as the password: the field stays empty unless replaced.
function cameraRow(camera) {
  const masked = camera.rtsp_url.includes(":***@");
  const fields = {
    name: input("name", camera.name),
    rtsp_url: input("rtsp_url", masked ? "" : camera.rtsp_url,
      masked ? { placeholder: `${camera.rtsp_url} (type a new URL to replace)` } : {}),
    size: sizeSelect(camera.width, camera.height),
    fps: input("fps", camera.fps, { type: "number", min: 1, max: 30 }),
    enabled: input("enabled", camera.enabled, { type: "checkbox" }),
  };
  const save = element("button", null, "Save");
  const remove = element("button", null, "Delete");
  save.type = remove.type = "button";
  save.addEventListener("click", () => manage(async () => {
    const changes = {};
    if (fields.name.value !== camera.name) changes.name = fields.name.value;
    const url = fields.rtsp_url.value.trim();
    if (url && url !== camera.rtsp_url) changes.rtsp_url = url;
    const { width, height } = readSize(fields.size);
    if (width !== camera.width || height !== camera.height) Object.assign(changes, { width, height });
    if (Number(fields.fps.value) !== camera.fps) changes.fps = Number(fields.fps.value);
    if (fields.enabled.checked !== camera.enabled) changes.enabled = fields.enabled.checked;
    if (Object.keys(changes).length) await api("PATCH", `/api/cameras/${camera.id}`, changes);
  }));
  remove.addEventListener("click", () => manage(async () => {
    if (confirm(`Delete ${camera.name}? Its event history is kept.`)) {
      await api("DELETE", `/api/cameras/${camera.id}`);
    }
  }));
  const cells = [fields.name, fields.rtsp_url, fields.size, fields.fps, fields.enabled,
    camera.status?.state ?? "–", element("span", null, save, " ", remove)];
  return element("tr", null, ...cells.map((cell) => element("td", null, cell)));
}

// Run a change, show its error if any, then reload the table (the grid follows by itself).
async function manage(change) {
  const error = $("#manage-error");
  error.hidden = true;
  try {
    await change();
  } catch (problem) {
    error.textContent = problem.message;
    error.hidden = false;
  }
  const cameras = await api("GET", "/api/cameras");
  $("#manage-rows").replaceChildren(...cameras.map(cameraRow));
}

const newRow = $("#manage-new");
newRow.querySelector(".size").append(sizeSelect());
$("#manage-add").addEventListener("click", () => manage(async () => {
  const field = (name) => newRow.querySelector(`[name="${name}"]`);
  await api("POST", "/api/cameras", {
    name: field("name").value.trim(),
    rtsp_url: field("rtsp_url").value.trim(),
    fps: Number(field("fps").value),
    ...readSize(newRow.querySelector(".size select")),
  });
  field("name").value = field("rtsp_url").value = "";
}));
$("#manage-open").addEventListener("click", () => {
  manage(async () => {}); // load the table
  $("#manage").showModal();
});

$("#layout").value = String(ui.layout);
$("#layout").addEventListener("change", (event) => {
  ui.layout = Number(event.target.value);
  store("layout", ui.layout);
  ui.page = 0;
  renderGrid();
});
$("#prev").addEventListener("click", () => {
  ui.page = Math.max(0, ui.page - 1);
  renderGrid();
});
$("#next").addEventListener("click", () => {
  ui.page += 1;
  renderGrid();
});
document.addEventListener("visibilitychange", renderGrid); // hidden tab: every stream closes
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") $(".tile.expanded")?.classList.remove("expanded");
});
connectStatus();
