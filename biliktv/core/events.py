"""Thread-safe event broadcaster for Server-Sent Events (SSE) updates."""
import asyncio
import json
import threading
import time


class EventBus:
    """Broadcast lightweight state-change notifications from worker threads to async HTTP clients."""

    def __init__(self):
        self._lock = threading.Lock()
        self._closed = False
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()

    def publish(self, topic: str, payload: dict | None = None) -> None:
        event = json.dumps({"topic": topic, "timestamp": time.time(), **(payload or {})}, ensure_ascii=False)
        with self._lock:
            targets = list(self._subscribers)
        for loop, queue in targets:
            loop.call_soon_threadsafe(self._offer, queue, event)

    @staticmethod
    def _offer(queue: asyncio.Queue, event: str) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        queue.put_nowait(event)

    def close(self):
        with self._lock:
            self._closed = True
        self.publish("shutdown")

    async def stream(self):
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
        entry = (loop, queue)
        with self._lock:
            self._subscribers.add(entry)
        try:
            yield f"data: {json.dumps({'topic': 'connected', 'timestamp': time.time()})}\n\n"
            while not self._closed:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {data}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            with self._lock:
                self._subscribers.discard(entry)
