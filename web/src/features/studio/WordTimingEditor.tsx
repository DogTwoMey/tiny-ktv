import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Alert, Button, Stack, TextField, Typography } from "@mui/material";
import { adjustTimingBlock, lyricCharacters, parseNotation, progress, wordsFromTimingBlocks } from "../../lyrics";
import type { Word } from "../../types";

const colors = ["#78C8FF", "#FF91C3", "#D5B4F3", "#F4B568", "#73D4B7"];

interface Props {
  text: string;
  start: number;
  end: number;
  words?: Word[];
  blocks?: Word[];
  time: number;
  playing: boolean;
  onChange: (blocks: Word[], words: Word[]) => void;
  onSeek: (time: number) => void;
}

export default function WordTimingEditor({ text, start, end, words, blocks, time, playing, onChange, onSeek }: Props) {
  const [selected, setSelected] = useState(0);
  const [splitAfter, setSplitAfter] = useState(0);
  const [error, setError] = useState("");
  const drag = useRef<{
    x: number;
    width: number;
    blocks: Word[];
    index: number;
    edge: "start" | "end";
    pointerId: number;
  } | null>(null);
  const timeline = useRef<HTMLDivElement>(null);

  let plain = "";
  let inputError = "";
  try {
    plain = parseNotation(text)
      .map((token) => token.text)
      .join("");
  } catch (cause) {
    inputError = (cause as Error).message;
  }

  const compatible = (items?: Word[]) =>
    items?.length &&
    items.map((item) => item.text).join("") === plain &&
    items.every((item) => item.start >= start && item.end <= end);
  const items = compatible(blocks) ? blocks! : compatible(words) ? words! : [{ text: plain, start, end }];
  const index = Math.min(selected, items.length - 1);
  const block = items[index];
  const characters = lyricCharacters(block.text);
  const boundary = splitAfter > 0 && splitAfter < characters.length ? splitAfter : Math.ceil(characters.length / 2);
  const span = end - start;

  const update = (next: Word[]) => {
    try {
      onChange(next, wordsFromTimingBlocks(plain, start, end, next));
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  const adjust = (from: number, to: number, edge: "start" | "end", original = items, selectedIndex = index) => {
    try {
      update(adjustTimingBlock(original, selectedIndex, from, to, start, end, edge));
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  const choose = (value: number) => {
    setSelected(value);
    setSplitAfter(0);
  };

  const activeIndex = items.findIndex((item) => item.start <= time && time < item.end);
  const active = items[activeIndex];
  const fraction = active ? progress(active.start, active.end, time) : 0;
  useEffect(() => {
    if (!playing || activeIndex < 0 || activeIndex === index || drag.current) return;
    if (document.activeElement?.closest(".word-block-controls")) return;
    choose(activeIndex);
  }, [playing, activeIndex, time]);

  const split = () => {
    const pivot = Math.round((block.start + ((block.end - block.start) * boundary) / characters.length) * 1000) / 1000;
    update([
      ...items.slice(0, index),
      { ...block, text: characters.slice(0, boundary).join(""), end: pivot },
      { ...block, text: characters.slice(boundary).join(""), start: pivot },
      ...items.slice(index + 1),
    ]);
    choose(index + 1);
  };

  const remove = () => {
    const left = index > 0 ? index - 1 : 0;
    const pair = items.slice(left, left + 2);
    update([
      ...items.slice(0, left),
      { text: pair.map((item) => item.text).join(""), start: pair[0].start, end: pair[1].end },
      ...items.slice(left + 2),
    ]);
    choose(left);
  };

  const minimumDuration = Math.max(0.01, characters.length * 0.001);
  const colorStyle = (i: number) => ({ "--block-color": colors[i % colors.length] }) as CSSProperties;

  return (
    <details className="word-block-editor" open>
      <summary>色块逐字打点（{items.length} 个色块）</summary>
      <Typography variant="caption" color="text.secondary">
        每块内按字匀速。点击歌词选择分界字，再添加色块；拖拽左右边缘调整起止时间，可留空隙。选中边缘后用方向键微调，Shift 精调。
      </Typography>
      {(inputError || error) && (
        <Alert severity="error" sx={{ mt: 1 }}>
          {inputError || error}
        </Alert>
      )}
      <fieldset disabled={!!inputError || !Number.isFinite(span) || span <= 0} className="word-block-controls">
        <div className="word-block-lyrics" aria-label="歌词色块对应">
          {items.flatMap((item, i) =>
            lyricCharacters(item.text).map((char, offset, chars) => (
              <button
                type="button"
                key={`${i}-${offset}`}
                style={colorStyle(i)}
                className={i === index && offset + 1 === splitAfter ? "split-after" : ""}
                aria-current={i === activeIndex && offset === Math.floor(fraction * chars.length) ? "time" : undefined}
                aria-label={`在“${char}”后分块`}
                aria-pressed={i === index && offset + 1 === splitAfter}
                onClick={() => {
                  setSelected(i);
                  setSplitAfter(offset + 1);
                }}
              >
                {char}
              </button>
            )),
          )}
        </div>
        <div className="word-block-scale">
          <span>{start.toFixed(2)} 秒</span>
          <span>{end.toFixed(2)} 秒</span>
        </div>
        <div ref={timeline} className="word-block-timeline" aria-label="色块时间轴">
          {items.map((item, i) => (
            <div
              key={i}
              className="word-timing-block"
              data-selected={i === index}
              data-playing={i === activeIndex}
              style={{
                ...colorStyle(i),
                left: `${((item.start - start) / span) * 100}%`,
                width: `${((item.end - item.start) / span) * 100}%`,
              }}
              title={`${item.text} · ${item.start.toFixed(2)}–${item.end.toFixed(2)} 秒`}
            >
              <button
                type="button"
                className="word-block-label"
                aria-label={`色块 ${i + 1}：${item.text}`}
                aria-pressed={i === index}
                onClick={() => choose(i)}
                onDoubleClick={() => onSeek(item.start)}
              >
                <span>{item.text}</span>
                <small>{(item.end - item.start).toFixed(2)} 秒</small>
              </button>
              {(["start", "end"] as const).map((edge) => {
                const minimum = Math.max(0.01, lyricCharacters(item.text).length * 0.001);
                const from = edge === "start" ? (items[i - 1]?.end ?? start) : item.start + minimum;
                const to = edge === "start" ? item.end - minimum : (items[i + 1]?.start ?? end);
                const resize = (value: number, original = items, selectedIndex = i) =>
                  adjust(
                    edge === "start" ? value : original[selectedIndex].start,
                    edge === "end" ? value : original[selectedIndex].end,
                    edge,
                    original,
                    selectedIndex,
                  );
                return (
                  <button
                    key={edge}
                    type="button"
                    role="slider"
                    className={`word-block-edge word-block-edge-${edge}`}
                    aria-label={`色块 ${i + 1} ${edge === "start" ? "开始" : "结束"}时间`}
                    aria-orientation="horizontal"
                    aria-valuemin={from}
                    aria-valuemax={to}
                    aria-valuenow={item[edge]}
                    aria-valuetext={`${item[edge].toFixed(3)} 秒`}
                    title={`拖拽调整${edge === "start" ? "开始" : "结束"}时间`}
                    onClick={() => choose(i)}
                    onKeyDown={(event) => {
                      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
                      event.preventDefault();
                      choose(i);
                      resize(
                        event.key === "Home"
                          ? from
                          : event.key === "End"
                            ? to
                            : item[edge] + (event.key === "ArrowLeft" ? -1 : 1) * (event.shiftKey ? 0.01 : 0.05),
                      );
                    }}
                    onPointerDown={(event) => {
                      if (event.button !== 0) return;
                      event.preventDefault();
                      event.currentTarget.focus();
                      choose(i);
                      drag.current = {
                        x: event.clientX,
                        width: timeline.current?.getBoundingClientRect().width || 1,
                        blocks: items,
                        index: i,
                        edge,
                        pointerId: event.pointerId,
                      };
                      event.currentTarget.setPointerCapture(event.pointerId);
                    }}
                    onPointerMove={(event) => {
                      const active = drag.current;
                      if (!active || active.pointerId !== event.pointerId || active.edge !== edge) return;
                      resize(
                        active.blocks[active.index][edge] + ((event.clientX - active.x) / active.width) * span,
                        active.blocks,
                        active.index,
                      );
                    }}
                    onPointerUp={() => {
                      drag.current = null;
                    }}
                    onPointerCancel={() => {
                      drag.current = null;
                    }}
                    onLostPointerCapture={() => {
                      drag.current = null;
                    }}
                  />
                );
              })}
            </div>
          ))}
          {time >= start && time <= end && (
            <i className="word-block-playhead" style={{ left: `${((time - start) / span) * 100}%` }} />
          )}
        </div>
        <Stack direction="row" spacing={1} useFlexGap sx={{ my: 1, flexWrap: "wrap" }}>
          <Button size="small" onClick={split} disabled={characters.length < 2}>
            添加色块
          </Button>
          <Button size="small" onClick={remove} disabled={items.length < 2} title="歌词并入相邻色块">
            删除色块
          </Button>
          <Button size="small" onClick={() => onSeek(block.start)}>
            试听此块
          </Button>
        </Stack>
        <Typography variant="body2">
          色块 {index + 1} · {block.text}
        </Typography>
        <div className="word-block-times">
          <TextField
            size="small"
            type="number"
            label="色块开始（秒）"
            value={block.start}
            slotProps={{ htmlInput: { step: 0.01, min: items[index - 1]?.end ?? start, max: block.end - minimumDuration } }}
            onChange={(event) => adjust(Number(event.target.value), block.end, "start")}
          />
          <TextField
            size="small"
            type="number"
            label="色块结束（秒）"
            value={block.end}
            slotProps={{ htmlInput: { step: 0.01, min: block.start + minimumDuration, max: items[index + 1]?.start ?? end } }}
            onChange={(event) => adjust(block.start, Number(event.target.value), "end")}
          />
        </div>
        <Stack direction="row" spacing={1} useFlexGap sx={{ mt: 1, flexWrap: "wrap" }}>
          <Button size="small" variant="outlined" onClick={() => update(items)}>
            生成逐字时间
          </Button>
          <Button
            size="small"
            onClick={() => {
              update([{ text: plain, start, end }]);
              choose(0);
            }}
          >
            整句一个色块
          </Button>
        </Stack>
      </fieldset>
    </details>
  );
}
