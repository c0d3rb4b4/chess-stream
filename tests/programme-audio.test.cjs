const { test } = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

function graph(rate) {
  const messages = [];
  class AudioNode {
    constructor(context) { this.context = context; }
    connect(...args) { this.connections = args; return args[0]; }
    disconnect(...args) { this.disconnected = args; }
  }
  class AnalyserNode extends AudioNode {}
  class AudioContext {
    constructor() { this.destination = new AudioNode(this); }
    createScriptProcessor() { return this.tap = new AudioNode(this); }
  }
  const context = new AudioContext();
  const analyser = new AnalyserNode(context);
  const programmePCM = { postMessage: data => messages.push(Buffer.from(data, "base64")) };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../mac/programme-audio.js"), "utf8"),
    { AudioContext, AudioNode, AnalyserNode, btoa, window: { webkit: { messageHandlers: { programmePCM } } } });
  function samples(count) {
    const left = new Float32Array(count).fill(0.5);
    const right = new Float32Array(count).fill(-0.25);
    const speakers = new Float32Array(count).fill(1);
    context.tap.onaudioprocess({
      inputBuffer: { numberOfChannels: 2, sampleRate: rate, getChannelData: i => i ? right : left },
      outputBuffer: { numberOfChannels: 2, getChannelData: () => speakers }
    });
    assert.ok(speakers.every(value => !value));
  }
  return { context, analyser, samples, messages };
}

test("intercepts the programme destination and preserves Web Audio connection overloads", () => {
  const { context, analyser } = graph(48000);
  const other = {};
  assert.equal(analyser.connect(other), other);
  assert.equal(context.tap, undefined);
  assert.equal(analyser.connect(context.destination, 0, 0), context.destination);
  assert.deepEqual(analyser.connections, [context.tap, 0, 0]);
  analyser.disconnect(context.destination, 0);
  assert.deepEqual(analyser.disconnected, [context.tap, 0]);
  analyser.disconnect(0);
  assert.deepEqual(analyser.disconnected, [0]);
});

for (const rate of [44100, 48000, 96000]) {
  test(`produces stereo 48 kHz PCM continuously at a ${rate} Hz source rate`, () => {
    const { context, analyser, samples, messages } = graph(rate);
    analyser.connect(context.destination);
    for (let left = rate; left > 0; left -= 128) samples(Math.min(128, left));
    assert.equal(messages.length, Math.floor(48000 / 2048));
    for (const block of messages) {
      assert.equal(block.length, 8192);
      assert.equal(block.readInt16LE(0), 16384);
      assert.equal(block.readInt16LE(2), -8192);
      assert.equal(block.readInt16LE(8188), 16384);
    }
  });
}
