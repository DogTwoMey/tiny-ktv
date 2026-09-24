// Choose readable time marks for the visible span of a lyric timeline.
export function timelineTickStep(duration: number, zoom: number): number {
  const target = duration / (Math.max(1, zoom) * 8);
  return [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600].find(step => step >= target)
    ?? Math.ceil(target / 3600) * 3600;
}

// Keep the requested time near the middle of a horizontally scrolled timeline.
export function timelineScrollLeft(duration: number, time: number, viewport: number, content: number): number {
  if (duration <= 0 || viewport <= 0 || content <= viewport) return 0;
  return Math.max(0, Math.min(content - viewport, time / duration * content - viewport / 2));
}
