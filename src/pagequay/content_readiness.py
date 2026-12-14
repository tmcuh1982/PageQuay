"""Domain-independent, bounded observation of rendered content and network activity."""

import asyncio
import time
from pathlib import Path

from .errors import PQError
from .page_reader import isolated_read

PROBE = Path(__file__).with_suffix(".js").read_text()
STABLE_SECONDS = 1.0


class LoadingActivity:
    """Observe relevant requests from tab registration, including in-flight fetches.

    No response bodies or URLs are retained. Long polling may exhaust the caller's
    deadline; WebSockets, event streams and lazy images are not readiness signals.
    """

    def __init__(self, page):
        self.pending = set()
        self.revision = 0
        self.limited = False
        page.on("request", self.started)
        page.on("requestfinished", self.finished)
        page.on("requestfailed", self.finished)

    def started(self, request):
        if request.resource_type in {"document", "script", "stylesheet", "xhr", "fetch"}:
            self.revision += 1
            if len(self.pending) < 1024:
                self.pending.add(request)
            else:
                self.limited = True

    def finished(self, request):
        if request in self.pending:
            self.pending.remove(request)
            self.revision += 1


async def wait_for_content_ready(page, expected_url, *, deadline, check, activity=None):
    """Wait for loaded, non-busy visible documents and one second of stability.

    This is an observation, not proof that no future timer or user action can add
    content. The supplied deadline bounds polling and all reads; no site rules,
    automatic scrolling or pagination. Authorization/scope/challenge checks remain
    the caller's responsibility via check().
    """
    previous = None
    stable_since = None
    started = time.monotonic()
    # Keep time for observing and reading even under a one-second policy. Normal
    # budgets require one second; unusually short budgets report their shorter
    # observed window explicitly instead of silently claiming a full second.
    quiet_seconds = min(STABLE_SECONDS, max(0.1, (deadline - started) / 2))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise PQError(
                "TIMEOUT",
                "Rendered content did not stabilize",
                504,
                details={"cause": "content_not_ready"},
            )
        try:
            async with asyncio.timeout(remaining):
                await check()
                revision = activity.revision if activity else 0
                frames = [page.main_frame, *(f for f in page.frames if f != page.main_frame)]
                states, identities = [], []
                limited = len(frames) > 32 or bool(activity and activity.limited)
                for frame in frames[:32]:
                    if frame != page.main_frame:
                        handle = await frame.frame_element()
                        try:
                            if (
                                not await handle.is_visible()
                                or await handle.get_attribute("aria-hidden") == "true"
                            ):
                                continue
                        finally:
                            await handle.dispose()
                    if len(states) >= 8:
                        limited = True
                        break
                    state = await isolated_read(page, PROBE, None, frame=frame, max_bytes=8192)
                    states.append(state)
                    identities.append(
                        (frame, state.get("url"), state.get("document_id"), state.get("signature"))
                    )
                    limited |= bool(state.get("limited"))
                await check()
                ready = bool(states) and all(s.get("ready") for s in states)
                ready &= states[0].get("url") == page.url
                if activity:
                    ready &= (
                        not activity.pending
                        and not activity.limited
                        and revision == activity.revision
                    )
                signature = (identities, revision)
        except TimeoutError:
            raise PQError(
                "TIMEOUT",
                "Content readiness deadline exhausted",
                504,
                details={"cause": "content_not_ready"},
            ) from None
        except PQError as exc:
            if (exc.details or {}).get("cause") != "WORLD_NOT_FOUND":
                raise
            ready = False
        now = time.monotonic()
        if ready:
            if signature != previous:
                previous, stable_since = signature, now
            elif now - stable_since >= quiet_seconds:
                return {
                    "status": "stable",
                    "strategy": "rendered_content_and_network",
                    "stable_ms": round(quiet_seconds * 1000),
                    "wait_ms": round((now - started) * 1000),
                    "documents_observed": len(states),
                    "observation_limited": limited,
                    "network_observed": activity is not None,
                    "completion_guaranteed": False,
                }
        else:
            previous, stable_since = None, None
        await asyncio.sleep(min(0.25, max(0, deadline - time.monotonic())))
