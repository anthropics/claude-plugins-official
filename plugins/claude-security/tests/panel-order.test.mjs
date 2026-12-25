import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";

const scanPath = resolve(dirname(fileURLToPath(import.meta.url)), "..", "workflows", "scan.js");
const source = readFileSync(scanPath, "utf8");
const start = source.indexOf("function panelsBy(");
const end = source.indexOf("async function voteInWaves(", start);
assert.ok(start >= 0 && end > start, "panelsBy must exist in workflows/scan.js");

function loadPanels() {
  const calls = [];
  const context = {
    LENSES: ["a", "b", "c"],
    panelsAtOnce: [],
    castVotes: async f => {
      // On a resume, cached first-two votes for the first candidate return
      // immediately while later candidates still run live.
      if (f !== "f1") await new Promise(done => setTimeout(done, 10));
      calls.push(`firstTwo:${f}`);
      return [f, "a"];
    },
    castVote: async f => {
      calls.push(`third:${f}`);
      return [f, "c"];
    },
    pipeline: async (items, fn) => Promise.all(items.map(fn)),
    tally: (f, cast) => ({ f, cast }),
    settledBy: () => null,
    console,
  };
  vm.createContext(context);
  vm.runInContext(`${source.slice(start, end)}\nthis.panelsBy = panelsBy;`, context);
  const panels = context.panelsBy({ tally: context.tally, settledBy: context.settledBy });
  return { panels, calls };
}

test("panelsBy requests every first-two vote before any third vote (resume-safe order)", async () => {
  const { panels, calls } = loadPanels();
  const panelFn = panels.panelsOf
    ? queue => panels.panelsOf(queue)
    : queue => Promise.all(queue.map(panels.panelOf));
  const results = await panelFn(["f1", "f2", "f3"]);
  assert.equal(results.length, 3);
  assert.deepEqual(calls, [
    "firstTwo:f1",
    "firstTwo:f2",
    "firstTwo:f3",
    "third:f1",
    "third:f2",
    "third:f3",
  ]);
});
