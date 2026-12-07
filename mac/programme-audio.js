// Installed before the director's scripts in the main WKWebView document.
(() => {
  const handler = window.webkit.messageHandlers.programmePCM;
  const taps = new WeakMap();
  const connect = AudioNode.prototype.connect;
  const disconnect = AudioNode.prototype.disconnect;
  const outputRate = 48000;
  const framesPerMessage = 2048;

  function captureAudio(event, state) {
    const input = event.inputBuffer;
    const left = input.getChannelData(0);
    const right = input.numberOfChannels > 1 ? input.getChannelData(1) : left;
    // Keep the graph connected and pulled, but never play either layout locally.
    for (let ch = 0; ch < event.outputBuffer.numberOfChannels; ch++) {
      event.outputBuffer.getChannelData(ch).fill(0);
    }
    for (let index = 0; index < left.length; index++) {
      // Both clocks use integer ticks. Retain phase and the previous source
      // samples across callbacks for continuous conversion (e.g. 44.1 -> 48 kHz).
      while (state.nextOutput <= state.inputTime) {
        const fraction = 1 - (state.inputTime - state.nextOutput) / outputRate;
        const l = state.previousL + (left[index] - state.previousL) * fraction;
        const r = state.previousR + (right[index] - state.previousR) * fraction;
        state.view.setInt16(state.frames * 4, pcm16(l), true);
        state.view.setInt16(state.frames * 4 + 2, pcm16(r), true);
        state.nextOutput += input.sampleRate;
        if (++state.frames === framesPerMessage) {
          handler.postMessage(btoa(String.fromCharCode(...state.bytes)));
          state.frames = 0;
        }
      }
      state.previousL = left[index];
      state.previousR = right[index];
      state.inputTime += outputRate;
    }
  }

  function pcm16(sample) {
    return Math.round(Math.max(-1, Math.min(1, sample)) * (sample < 0 ? 32768 : 32767));
  }

  function tapFor(context) {
    let tap = taps.get(context);
    if (!tap) {
      // Available in WKWebView on macOS 13+, including pages with a strict CSP.
      tap = context.createScriptProcessor(framesPerMessage, 2, 2);
      const bytes = new Uint8Array(framesPerMessage * 4);
      const state = { bytes, view: new DataView(bytes.buffer), frames: 0, inputTime: 0,
        nextOutput: 0, previousL: 0, previousR: 0 };
      tap.onaudioprocess = event => captureAudio(event, state);
      connect.call(tap, context.destination);
      taps.set(context, tap);
      if (context.state === "suspended") void context.resume().catch(() => {});
    }
    return tap;
  }

  // ProgrammeMusic routes the top-level player's MediaElementSource through
  // its analyser to the destination. The operator's silent analyser has no
  // destination connection. Leave its input and other Web Audio uses alone.
  AnalyserNode.prototype.connect = function (...args) {
    const destination = args[0];
    if (destination !== this.context.destination || !(this.context instanceof AudioContext)) {
      return connect.apply(this, args);
    }
    args[0] = tapFor(this.context);
    connect.apply(this, args);
    return destination;
  };
  AnalyserNode.prototype.disconnect = function (...args) {
    if (args[0] === this.context.destination && taps.has(this.context)) {
      args[0] = taps.get(this.context);
    }
    return disconnect.apply(this, args);
  };
})();
