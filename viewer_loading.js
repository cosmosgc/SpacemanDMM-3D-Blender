// Resolve quality per map: some catalogs contain only the performance export.
export function resolveMapQuality(entry, preferPerformance) {
  const performanceOnly = Boolean(entry.performance_url) && entry.url === entry.performance_url;
  const performance = performanceOnly || (preferPerformance && Boolean(entry.performance_url));
  return {
    performance,
    canSwitch: Boolean(entry.performance_url) && !performanceOnly,
    path: performance ? entry.performance_url : entry.url,
  };
}

// Content-Length may be missing (or describe compressed bytes). In that case
// report downloaded bytes without inventing a percentage.
export async function readModelResponse(response, onProgress) {
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const length = Number(response.headers.get("Content-Length"));
  const total = !response.headers.get("Content-Encoding") && length > 0 ? length : null;
  if (!response.body) return response.arrayBuffer();
  const reader = response.body.getReader();
  const chunks = [];
  let loaded = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      chunks.push(value);
      loaded += value.byteLength;
      onProgress(loaded, total);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(loaded);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return bytes.buffer;
}
