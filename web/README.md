# tiny-ktv Studio client

Responsive React + TypeScript client built with the MIT-licensed Material UI library. The same interface covers creation, the local resource library, lyric review, playback queues, DLNA control and shared host preferences.

## Develop

Use Node.js 22.12+ (validated with 22.23.1) and run from this directory:

```powershell
npm ci
npm run dev
```

Start the Python studio on `127.0.0.1:8930` separately. Vite serves on loopback and proxies `/api` to that host, rewriting its origin to satisfy the backend's same-origin policy. Open the Vite address with `#token=<host access token>` once, or enter the token in the connection dialog. The client removes that fragment from browser history and keeps the token only in session storage. Never embed a token in source files or a production build.

## Build and check

```powershell
npm test
npm run build
```

`dist/` is served by the Python host in production. Deploy the client and API on the same origin. Native media elements and download links use the backend's authenticated read-only media routes. The service worker caches only the application shell; API responses, projects and media are excluded. Mobile generation still runs on the connected host.

The browser offers home-screen installation where supported. Service workers require a secure context (HTTPS or localhost); ordinary LAN HTTP provides the responsive interface but does not provide full PWA installation or offline behavior. Browser fullscreen availability varies on mobile devices.

## Lyric behavior

The editor preserves the version 1 project schema and its optimistic concurrency revision. A conflict keeps local edits visible; reload deliberately to accept the other revision. Explicit lyric edits invalidate stale word timestamps and reset that row's reviewed flag. LRC imports provide line times; automatic word highlighting uses actual aligned word/group timestamps. Ruby stays above its original token while a timed group can cross token boundaries. Untimed rows remain static in karaoke mode. Whole-line sweep is a separate explicit style.

The original-vocal audition uses a separate review track for checking lyrics; normal practice playback uses one video element containing the processed audio. Screen offset affects browser preview only. Project timing and style determine exported subtitles and video.

## Sources

- [React documentation](https://react.dev/learn)
- [Material UI installation and peer dependencies](https://mui.com/material-ui/getting-started/installation/)
- [Vite build and runtime requirements](https://vite.dev/guide/)
