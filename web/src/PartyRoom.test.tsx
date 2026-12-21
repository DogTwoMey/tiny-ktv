import { expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import PartyRoom from "./features/room/PartyRoom";
import type { SingingQueue } from "./party";
import { defaults, type Asset } from "./types";

const newSong: Asset = {
  id: "11111111111111111111111111111111",
  title: "初夏夜航【双人合唱版】",
  kind: "project",
  created_at: 1797253082,
};

function singleSongQueue(overrides: Partial<SingingQueue["entries"][number]> = {}): SingingQueue {
  return {
    version: 1,
    revision: "rev-1",
    migrated: true,
    entries: [
      {
        id: "entry-1",
        asset_id: newSong.id,
        singer: "",
        key: 0,
        rate: 1,
        gains: {},
        status: "current",
        available: true,
        ...overrides,
      },
    ],
  };
}

function stage(assets: Asset[], queue: SingingQueue) {
  return renderToStaticMarkup(
    <PartyRoom
      assets={assets}
      queue={queue}
      settings={defaults}
      capabilities={{ sources: [], dlna: false, lan: false }}
      onQueue={() => {}}
      onAdd={async () => undefined}
      onOpenStudio={() => {}}
      goLibrary={() => {}}
      setCurrentId={() => {}}
    />,
  );
}

it("keeps one connection entry and counts only queued songs as waiting", () => {
  const queue = singleSongQueue();
  queue.entries.push(
    { ...queue.entries[0], id: "unavailable", status: "queued", available: false, asset_id: "missing" },
    { ...queue.entries[0], id: "queued", status: "queued", asset_id: "next" },
    { ...queue.entries[0], id: "guest", status: "pending", singer: "来宾" },
  );
  const html = stage([newSong, { ...newSong, id: "next", title: "另一首" }], queue);
  expect(html.match(/>设备与邀请</g)).toHaveLength(1);
  expect(html.match(/>点歌</g)).toHaveLength(1);
  expect(html).not.toContain("生成点歌二维码");
  expect(html).not.toContain("上传二维码图片");
  expect(html).toContain("待唱 2 · 待审核 1");
  expect(html).toContain("下一首 · 另一首");
  expect(html).toContain("更多操作：另一首");
  expect(html).toContain("接收");
  expect(html).toContain("婉拒");
});

it("prioritizes the next available song and offers a useful first step for an empty queue", () => {
  const queue = singleSongQueue({ status: "queued" });
  const waiting = stage([newSong], queue);
  expect(waiting).toContain("开始演唱");
  expect(waiting).not.toContain("选一首歌开唱");
  queue.entries = [];
  expect(stage([newSong], queue)).toContain("选一首歌开唱");
  const empty = stage([{ ...newSong, readiness: ["媒体不可用"] }], queue);
  expect(empty).toContain("去曲库添加歌曲");
  expect(empty).not.toContain(">点歌<");
});

it("renders the video player stage when only one new project song is active even before project metadata resolves", () => {
  const html = stage([newSong], singleSongQueue());
  expect(html).toContain("正在演唱");
  expect(html).toContain("初夏夜航【双人合唱版】");
  expect(html).toContain('class="player ');
  expect(html).toContain(`<video`);
  expect(html).toContain(`/api/assets/${newSong.id}/media`);
});

it("renders the video player when prepared_asset_id completes before library state refreshes", () => {
  const preparedId = "22222222222222222222222222222222";
  const html = stage([newSong], singleSongQueue({ key: -3, prepared_asset_id: preparedId }));
  expect(html).toContain('class="player ');
  expect(html).toContain(`/api/assets/${preparedId}/media`);
});

it("renders a fallback playable stream even if queue state arrives before the new song enters library assets", () => {
  const html = stage([], singleSongQueue());
  expect(html).toContain('class="player ');
  expect(html).toContain(`/api/assets/${newSong.id}/media`);
});
