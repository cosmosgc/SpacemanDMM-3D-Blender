import assert from "node:assert/strict";
import test from "node:test";
import { readModelResponse, resolveMapQuality } from "../viewer_loading.js";

test("quality reflects the actual export and only allows distinct variants", () => {
  const onlyPerformance = { url: "fast.glb", performance_url: "fast.glb" };
  assert.deepEqual(resolveMapQuality(onlyPerformance, false), { performance: true, canSwitch: false, path: "fast.glb" });
  assert.deepEqual(resolveMapQuality({ url: "high.glb" }, true), { performance: false, canSwitch: false, path: "high.glb" });
  const both = { url: "high.glb", performance_url: "fast.glb" };
  assert.equal(resolveMapQuality(both, false).path, "high.glb");
  assert.deepEqual(resolveMapQuality(both, true), { performance: true, canSwitch: true, path: "fast.glb" });
});

function response(headers) {
  return new Response(new ReadableStream({
    start(controller) {
      controller.enqueue(new Uint8Array([1, 2]));
      controller.enqueue(new Uint8Array([3, 4, 5]));
      controller.close();
    },
  }), { headers });
}

test("streamed model preserves bytes and reports download progress", async () => {
  const updates = [];
  const bytes = await readModelResponse(response({ "Content-Length": "5" }), (...values) => updates.push(values));
  assert.deepEqual([...new Uint8Array(bytes)], [1, 2, 3, 4, 5]);
  assert.deepEqual(updates, [[2, 5], [5, 5]]);
});

test("unknown and compressed lengths do not produce misleading percentages", async () => {
  for (const headers of [{}, { "Content-Length": "3", "Content-Encoding": "gzip" }]) {
    const updates = [];
    await readModelResponse(response(headers), (...values) => updates.push(values));
    assert.deepEqual(updates, [[2, null], [5, null]]);
  }
});

test("HTTP and interrupted download failures reach the retry UI", async () => {
  await assert.rejects(readModelResponse(new Response("", { status: 404 }), () => {}), /HTTP 404/);
  const failed = new Response(new ReadableStream({
    start(controller) { controller.error(new DOMException("Cancelled", "AbortError")); },
  }));
  await assert.rejects(readModelResponse(failed, () => {}), { name: "AbortError" });
  assert.equal(failed.body.locked, false);
});
