import { expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import CastPanel from "./features/room/CastPanel";
import type { Asset } from "./types";

const project: Asset = { id: "project", title: "Song", kind: "project", created_at: 1 };
const exported: Asset = { id: "export", title: "Song", kind: "video", created_at: 2, source_asset_id: project.id };

it("offers casting for an exported video when the singing queue still selects its project", () => {
  const html = renderToStaticMarkup(<CastPanel asset={project} assets={[exported, project]} />);
  expect(html).toContain("投屏所选成片");
  expect(html).toContain('<option value="export" selected=""');
  expect(html).toContain("投屏成片");
});

it("selects the newest related MP4 and lists other playable videos for manual selection", () => {
  const newer = { ...exported, id: "newer", created_at: 3 };
  const missing = { ...exported, id: "missing", created_at: 5, readiness: ["媒体不可用"] };
  const unrelated = { ...exported, id: "other", created_at: 4, source_asset_id: "other-project" };
  const html = renderToStaticMarkup(<CastPanel asset={project} assets={[exported, unrelated, missing, newer, project]} />);
  expect(html).toContain('<option value="newer" selected=""');
  expect(html).toContain('<option value="other"');
  expect(html).not.toContain('<option value="missing"');
  expect(renderToStaticMarkup(<CastPanel asset={exported} assets={[exported, newer]} />))
    .toContain('<option value="export" selected=""');
});

it("offers a keyboard accessible image picker and a wrapping link field for room pairing", () => {
  const html = renderToStaticMarkup(<CastPanel />);
  expect(html).toContain("上传二维码图片");
  expect(html).toContain('type="file"');
  expect(html).toContain('accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"');
  expect(html).toContain('aria-label="选择包厢二维码图片"');
  expect(html).toContain("<textarea");
  expect(html).toContain("连接包厢");
  expect(html).toContain("认证和视频发送由 tiny-ktv 主机完成");
});
