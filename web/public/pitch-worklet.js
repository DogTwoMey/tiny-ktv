// Stereo phase-aligned dual-grain Hann pitch shifter running on the Web Audio render thread.
const RING_SIZE = 16384;
const RING_MASK = RING_SIZE - 1;
const GRAIN = 2048;
const TWO_PI = Math.PI * 2;

class BiliKtvPitchShifter extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ringL = new Float32Array(RING_SIZE);
    this.ringR = new Float32Array(RING_SIZE);
    this.writePos = 0;
    this.phase = 0;
    this.offset1 = 0;
    this.offset2 = 0;
    this.targetRatio = 1;
    this.currentRatio = 1;
    this.port.onmessage = (event) => {
      const semitones = Number(event.data?.semitones);
      if (Number.isFinite(semitones)) {
        const clamped = Math.max(-12, Math.min(12, semitones));
        this.targetRatio = Math.pow(2, clamped / 12);
      }
    };
  }

  sampleRing(buf, delay) {
    let pos = this.writePos - delay;
    while (pos < 0) pos += RING_SIZE;
    const idx0 = pos | 0;
    const frac = pos - idx0;
    const a = buf[idx0 & RING_MASK];
    const b = buf[(idx0 + 1) & RING_MASK];
    return a + (b - a) * frac;
  }

  // Align incoming grain phase against the active mid-window grain to suppress comb flutter.
  alignOffset(targetBaseDelay, refDelay) {
    let bestLag = 0;
    let bestScore = -1e30;
    for (let lag = 0; lag <= 320; lag += 8) {
      let score = 0;
      const candBase = targetBaseDelay + lag;
      for (let k = 0; k < 64; k += 4) {
        const refIdx = (this.writePos - ((refDelay + k) | 0) + RING_SIZE) & RING_MASK;
        const candIdx = (this.writePos - ((candBase + k) | 0) + RING_SIZE) & RING_MASK;
        score += this.ringL[refIdx] * this.ringL[candIdx] + this.ringR[refIdx] * this.ringR[candIdx];
      }
      if (score > bestScore) {
        bestScore = score;
        bestLag = lag;
      }
    }
    return bestLag;
  }

  process(inputs, outputs) {
    const input = inputs[0];
    const output = outputs[0];
    if (!output || !output.length) return true;
    const outL = output[0];
    const outR = output[1] || outL;
    const inL = input && input[0] ? input[0] : null;
    const inR = input && input[1] ? input[1] : inL;
    const frames = outL.length;

    for (let i = 0; i < frames; i++) {
      const sL = inL ? inL[i] : 0;
      const sR = inR ? inR[i] : 0;
      this.ringL[this.writePos] = sL;
      this.ringR[this.writePos] = sR;
      this.currentRatio += (this.targetRatio - this.currentRatio) * 0.004;

      if (Math.abs(this.currentRatio - 1) < 1e-4 && Math.abs(this.targetRatio - 1) < 1e-4) {
        outL[i] = sL;
        outR[i] = sR;
        this.phase = 0;
        this.offset1 = 0;
        this.offset2 = 0;
      } else {
        const ratio = this.currentRatio;
        const phi1 = this.phase;
        const phi2 = (phi1 + 0.5) % 1;
        const w1 = 0.5 * (1 - Math.cos(TWO_PI * phi1));
        const w2 = 1 - w1;
        const down = ratio < 1;
        const base1 = (down ? phi1 : 1 - phi1) * GRAIN;
        const base2 = (down ? phi2 : 1 - phi2) * GRAIN;
        const d1 = base1 + this.offset1;
        const d2 = base2 + this.offset2;

        outL[i] = this.sampleRing(this.ringL, d1) * w1 + this.sampleRing(this.ringL, d2) * w2;
        outR[i] = this.sampleRing(this.ringR, d1) * w1 + this.sampleRing(this.ringR, d2) * w2;

        const step = Math.abs(1 - ratio) / GRAIN;
        const nextPhi1 = (phi1 + step) % 1;
        const nextPhi2 = (nextPhi1 + 0.5) % 1;
        if (nextPhi1 < phi1) {
          const refDelay = (down ? 0.5 : 0.5) * GRAIN + this.offset2;
          this.offset1 = this.alignOffset(down ? 0 : GRAIN, refDelay);
        } else if (nextPhi2 < phi2) {
          const refDelay = (down ? 0.5 : 0.5) * GRAIN + this.offset1;
          this.offset2 = this.alignOffset(down ? 0 : GRAIN, refDelay);
        }
        this.phase = nextPhi1;
      }

      this.writePos = (this.writePos + 1) & RING_MASK;
    }
    return true;
  }
}

registerProcessor("biliktv-pitch-shifter", BiliKtvPitchShifter);
