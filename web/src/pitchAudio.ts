// Master Web Audio bus with real-time semitone pitch shifting via AudioWorklet.
export interface PitchBus {
  readonly context: AudioContext;
  readonly input: GainNode;
  setSemitones(semitones: number): void;
  resume(): Promise<void>;
  close(): Promise<void>;
}

export function createPitchBus(initialSemitones = 0): PitchBus | null {
  const Ctor =
    typeof window !== "undefined"
      ? window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      : undefined;
  if (!Ctor) return null;

  const context = new Ctor();
  const input = context.createGain();
  input.connect(context.destination);

  let semitones = Math.max(-12, Math.min(12, Number.isFinite(initialSemitones) ? initialSemitones : 0));
  let worklet: AudioWorkletNode | null = null;
  let closed = false;

  if (context.audioWorklet && typeof AudioWorkletNode !== "undefined") {
    void context.audioWorklet
      .addModule("/pitch-worklet.js")
      .then(() => {
        if (closed) return;
        const node = new AudioWorkletNode(context, "biliktv-pitch-shifter", {
          numberOfInputs: 1,
          numberOfOutputs: 1,
          outputChannelCount: [2],
        });
        node.port.postMessage({ semitones });
        try {
          input.disconnect(context.destination);
        } catch {
          /* Direct fallback connection already replaced. */
        }
        input.connect(node);
        node.connect(context.destination);
        worklet = node;
      })
      .catch(() => {
        /* Keep direct GainNode -> destination audio active if worklet fails to load. */
      });
  }

  return {
    context,
    input,
    setSemitones(next: number) {
      semitones = Math.max(-12, Math.min(12, Number.isFinite(next) ? next : 0));
      worklet?.port.postMessage({ semitones });
    },
    async resume() {
      if (!closed && context.state === "suspended") {
        await context.resume();
      }
    },
    async close() {
      if (closed) return;
      closed = true;
      worklet = null;
      await context.close().catch(() => {});
    },
  };
}
