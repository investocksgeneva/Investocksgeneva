// Thin fetch wrapper. Every request is same-origin: the built app is served
// by the same FastAPI process that serves /api, /track, and /art, so there
// is no configured base URL and nothing CORS-related to think about.

async function request(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    // FastAPI's own error shape (both HTTPException and our custom
    // RendererUnavailableError handler) is {"detail": "..."} -- surface
    // that plain string instead of the raw JSON blob when present.
    let detail = text;
    try {
      const parsed = JSON.parse(text);
      if (parsed && typeof parsed.detail === "string") detail = parsed.detail;
    } catch {
      // Not JSON -- use the raw response text as-is.
    }
    throw new Error(detail || `${response.status} ${response.statusText}`);
  }
  if (response.status === 204) return null;
  return response.json();
}

function post(path, body) {
  return request(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
}

function del(path) {
  return request(path, { method: "DELETE" });
}

export const api = {
  home: () => request("/api/home"),
  search: (q) => request(`/api/search?q=${encodeURIComponent(q)}`),

  artists: () => request("/api/artists"),
  artist: (id) => request(`/api/artists/${encodeURIComponent(id)}`),
  albums: () => request("/api/albums"),
  album: (id) => request(`/api/albums/${encodeURIComponent(id)}`),
  genres: () => request("/api/genres"),
  genre: (id) => request(`/api/genres/${encodeURIComponent(id)}`),
  years: () => request("/api/years"),
  year: (year) => request(`/api/years/${encodeURIComponent(year)}`),

  playlists: () => request("/api/playlists"),
  playlist: (id) => request(`/api/playlists/${encodeURIComponent(id)}`),
  createSmartPlaylist: (name, description, rules) => post("/api/playlists", { name, description, rules }),
  createManualPlaylist: (name, description) => post("/api/playlists/manual", { name, description }),
  addPlaylistItems: (playlistId, trackIds) =>
    post(`/api/playlists/${encodeURIComponent(playlistId)}/items`, { track_ids: trackIds }),
  removePlaylistItem: (playlistId, itemId) =>
    del(`/api/playlists/${encodeURIComponent(playlistId)}/items/${encodeURIComponent(itemId)}`),
  deletePlaylist: (id) => del(`/api/playlists/${encodeURIComponent(id)}`),

  statsSummary: (period) => request(`/api/stats/summary?period=${encodeURIComponent(period)}`),
  statsTop: (kind, period, limit = 20) =>
    request(`/api/stats/top?kind=${kind}&period=${encodeURIComponent(period)}&limit=${limit}`),
  statsEncore: (months = 12) => request(`/api/stats/encore?months=${months}`),
  statsWrapped: (year) => request(`/api/stats/wrapped/${encodeURIComponent(year)}`),

  setRating: (trackId, rating) => post(`/api/tracks/${encodeURIComponent(trackId)}/rating`, { rating }),
  lyrics: (trackId) => request(`/api/tracks/${encodeURIComponent(trackId)}/lyrics`),

  outputs: () => request("/api/outputs"),
  refreshOutputs: () => post("/api/outputs/refresh"),
  selectOutput: (id) => post(`/api/outputs/${encodeURIComponent(id)}/select`),

  nowPlaying: () => request("/api/now-playing"),
  queue: () => request("/api/queue"),
  playQueue: (trackIds, startIndex = 0) => post("/api/queue/play", { track_ids: trackIds, start_index: startIndex }),
  addToQueue: (trackIds) => post("/api/queue/add", { track_ids: trackIds }),

  resume: () => post("/api/playback/resume"),
  pause: () => post("/api/playback/pause"),
  stop: () => post("/api/playback/stop"),
  next: () => post("/api/playback/next"),
  // The this-device <audio> element's own "ended" event calls this instead
  // of plain next() -- see player.svelte.js's autoAdvance() -- so repeat-one
  // only replays a track that finished on its own, not one you skipped.
  autoNext: () => post("/api/playback/next?auto=true"),
  previous: () => post("/api/playback/previous"),
  seek: (positionSeconds) => post("/api/playback/seek", { position_seconds: positionSeconds }),
  setVolume: (level) => post("/api/playback/volume", { level }),
  setShuffle: (enabled) => post("/api/playback/shuffle", { enabled }),
  setRepeat: (mode) => post("/api/playback/repeat", { mode }),
  browserState: (playing) => post("/api/playback/browser-state", { playing }),
  reportProgress: (positionSeconds) => post("/api/playback/progress", { position_seconds: positionSeconds }),

  radioSearch: (q) => request(`/api/radio/search?q=${encodeURIComponent(q)}`),
  radioStations: () => request("/api/radio/stations"),
  radioSave: (station) => post("/api/radio/stations", station),
  radioRemove: (id) => del(`/api/radio/stations/${encodeURIComponent(id)}`),
  radioPlay: (station) => post("/api/radio/play", station),
};

const STREAM_EXTENSION_BY_CODEC = { FLAC: "flac", MP3: "mp3", WAV: "wav", AAC: "m4a", ALAC: "m4a" };

export function trackStreamUrl(track) {
  if (track.is_radio) return track.stream_url;
  const ext = STREAM_EXTENSION_BY_CODEC[track.codec] || "bin";
  return `/track/${track.id}.${ext}`;
}

export function formatDuration(totalSeconds) {
  if (totalSeconds == null || Number.isNaN(totalSeconds)) return "--:--";
  const seconds = Math.max(0, Math.round(totalSeconds));
  const minutes = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${minutes}:${String(secs).padStart(2, "0")}`;
}

const _compactNumber = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

export function formatCompactNumber(n) {
  return _compactNumber.format(n ?? 0);
}

export function hiResBadge(track) {
  if (!track) return null;
  const parts = [track.codec];
  if (track.bit_depth && track.sample_rate) {
    parts.push(`${track.bit_depth}/${Math.round(track.sample_rate / 1000)}`);
  } else if (track.sample_rate) {
    parts.push(`${Math.round(track.sample_rate / 1000)}kHz`);
  }
  return parts.filter(Boolean).join(" ");
}
