import { describe, expect, it } from "vitest";
import {
  activeSegmentIndex, chordLabel, chordNotes, chordRoman,
  songHarmonyMidi, type ChordQuality, type HarmonyKey, type HarmonySegment,
} from "./musicTheory";

const majorKey: HarmonyKey = { root: 0, mode: "major", confidence: 0.9 };
const minorKey: HarmonyKey = { root: 9, mode: "minor", confidence: 0.9 };
const segment = (root: number | null, quality: ChordQuality, start = 0, end = 1, confidence = 0.9): HarmonySegment =>
  ({ root, quality, start, end, confidence });

// Decode event timestamps so duration assertions do not depend on writer layout.
function midiEvents(midi: Uint8Array) {
  const view = new DataView(midi.buffer, midi.byteOffset, midi.byteLength);
  expect(new TextDecoder().decode(midi.slice(0, 4))).toBe("MThd");
  expect(view.getUint16(8)).toBe(0);
  expect(view.getUint16(10)).toBe(1);
  expect(view.getUint16(12)).toBe(480);
  expect(new TextDecoder().decode(midi.slice(14, 18))).toBe("MTrk");
  expect(view.getUint32(18)).toBe(midi.length - 22);
  let offset = 22, tick = 0;
  const events: { tick: number; status: number; data: number[] }[] = [];
  const variable = () => {
    let value = 0, next: number;
    do { next = midi[offset++]; value = value * 128 + (next & 127); } while (next & 128);
    return value;
  };
  while (offset < midi.length) {
    tick += variable();
    const status = midi[offset++];
    if (status === 255) {
      const type = midi[offset++], length = variable();
      events.push({ tick, status, data: [type, ...midi.slice(offset, offset + length)] });
      offset += length;
    } else {
      const length = status === 192 ? 1 : 2;
      events.push({ tick, status, data: [...midi.slice(offset, offset + length)] });
      offset += length;
    }
  }
  expect(offset).toBe(midi.length);
  return events;
}

describe("song harmony interpretation", () => {
  it.each([
    ["maj", "B", [59, 63, 66]], ["min", "Bm", [59, 62, 66]],
    ["7", "B7", [59, 63, 66, 69]], ["maj7", "Bmaj7", [59, 63, 66, 70]],
    ["min7", "Bm7", [59, 62, 66, 69]], ["dim", "Bdim", [59, 62, 65]],
    ["sus2", "Bsus2", [59, 61, 66]], ["sus4", "Bsus4", [59, 64, 66]],
  ] satisfies [ChordQuality, string, number[]][]) ("names and voices %s across the octave", (quality, label, notes) => {
    const chord = segment(11, quality);
    expect(chordLabel(chord)).toBe(label);
    expect(chordNotes(chord)).toEqual(notes);
  });

  it("keeps unknown chords silent and allows comparison of uncertain candidates", () => {
    for (const chord of [segment(null, "N"), segment(0, "N"), segment(null, "maj"), segment(-1, "maj"), segment(12, "maj"), segment(NaN, "maj")]) {
      expect(chordLabel(chord)).toBe("N");
      expect(chordNotes(chord)).toEqual([]);
    }
    expect(chordNotes(segment(0, "maj", 0, 1, 0.2))).toEqual([48, 52, 55]);
  });

  it("retains seventh quality without inferring a secondary dominant", () => {
    expect(chordRoman(segment(0, "maj7"), majorKey)).toBe("Imaj7");
    expect(chordRoman(segment(2, "min7"), majorKey)).toBe("ii7");
    expect(chordRoman(segment(7, "7"), majorKey)).toBe("V7");
    expect(chordRoman(segment(2, "7"), majorKey)).toBe("II7（非调内）");
    expect(chordRoman(segment(11, "dim"), majorKey)).toBe("vii°");
    expect(chordRoman(segment(5, "sus2"), majorKey)).toBe("IVsus2");
  });

  it("identifies possible parallel borrowing and minor raised leading tones", () => {
    expect(chordRoman(segment(5, "min"), majorKey)).toBe("iv（同主音借用可能）");
    expect(chordRoman(segment(8, "maj"), majorKey)).toBe("♭VI（同主音借用可能）");
    expect(chordRoman(segment(9, "maj"), minorKey)).toBe("I（同主音借用可能）");
    expect(chordRoman(segment(4, "7"), minorKey)).toBe("V7（升导音）");
    expect(chordRoman(segment(8, "dim"), minorKey)).toBe("vii°（升导音）");
    expect(chordRoman(segment(0, "maj"), minorKey)).toBe("III");
    expect(chordRoman(segment(0, "maj"), null)).toBe("—");
    expect(chordRoman(segment(null, "N"), majorKey)).toBe("—");
  });

  it("finds exact segment boundaries and leaves time gaps inactive", () => {
    const timeline = [segment(0, "maj", 1, 2), segment(null, "N", 2, 3), segment(7, "7", 4, 5)];
    for (const [time, index] of [[-1, -1], [0, -1], [1, 0], [1.999, 0], [2, 1], [3, -1], [4, 2], [5, -1], [NaN, -1]])
      expect(activeSegmentIndex(timeline, time)).toBe(index);
    expect(activeSegmentIndex([], 0)).toBe(-1);
  });
});

describe("song harmony MIDI", () => {
  it("preserves real seconds, leading rests, N segments, gaps and the song endpoint", () => {
    const events = midiEvents(songHarmonyMidi([
      segment(0, "maj7", 1.25, 2.5), segment(null, "N", 2.5, 3.5), segment(7, "7", 4.1, 5.75),
    ], 8));
    expect(events[0]).toEqual({ tick: 0, status: 255, data: [81, 7, 161, 32] });
    expect(events.filter((event) => event.status === 144).map((event) => [event.tick, event.data[0]]))
      .toEqual([[1200, 48], [1200, 52], [1200, 55], [1200, 59], [3936, 55], [3936, 59], [3936, 62], [3936, 65]]);
    expect(events.filter((event) => event.status === 128).map((event) => event.tick)).toEqual([2400, 2400, 2400, 2400, 5520, 5520, 5520, 5520]);
    expect(events.at(-1)).toEqual({ tick: 7680, status: 255, data: [47] });
  });

  it("releases an adjacent chord before retriggering its shared notes", () => {
    const events = midiEvents(songHarmonyMidi([segment(0, "maj", 0, 1), segment(0, "maj7", 1, 2)], 2));
    expect(events.filter((event) => event.tick === 960).map((event) => event.status)).toEqual([128, 128, 128, 144, 144, 144, 144]);
    expect(events.at(-1)?.tick).toBe(1920);
  });

  it("exports an entirely unvoiced song with its full duration", () => {
    for (const timeline of [[], [segment(null, "N", 0, 1200)], [segment(0, "maj", 0, 0.0001)]]) {
      const events = midiEvents(songHarmonyMidi(timeline, 1200));
      expect(events.filter((event) => [128, 144].includes(event.status))).toEqual([]);
      expect(events.at(-1)).toEqual({ tick: 1_152_000, status: 255, data: [47] });
    }
  });

  it("rejects overlapping, reversed or out-of-song segments and invalid durations", () => {
    for (const duration of [0, -1, NaN, Infinity, 300_000]) expect(() => songHarmonyMidi([], duration)).toThrow();
    for (const timeline of [
      [segment(0, "maj", -1, 1)], [segment(0, "maj", 1, 1)], [segment(0, "maj", 0, 3)],
      [segment(0, "maj", 0, 1.1), segment(7, "7", 1, 2)], [segment(null, "N", NaN, 1)],
    ]) expect(() => songHarmonyMidi(timeline, 2)).toThrow();
  });
});
