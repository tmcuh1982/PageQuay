import asyncio
import hashlib
import json
import time
from contextlib import suppress

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from .auth import digest
from .bounds import bounded_json
from .errors import PQError
from .storage import uid

ACTIVE = ("queued", "running", "waiting_for_human")


class Job:
    def __init__(self, manager, project, key_id, kind, scope):
        self.manager, self.project, self.key_id = manager, project, key_id
        self.id, self.kind, self.scope = uid(), kind, scope
        self.resume = asyncio.Event()
        self.status = "queued"
        self.task = None
        self.tab_id = None
        self.partial_result = None
        self.duration_ms = None
        self.request_id = None
        self.uncommitted_artifact = None
        self.deadline = None
        self.image_request = None
        self.image_failure = None
        self.cleanup_verified = False
        self.cancel_reason = "unknown"
        self.human_deadline = None
        self.human_verification = None

    def audit_details(self):
        return {
            "job_id": self.id,
            "request_id": self.request_id,
            "tab_id": self.tab_id,
            "function": self.kind,
            "duration_ms": self.duration_ms,
        }

    def check_authorization(self):
        project = self.manager.db.project(self.project["slug"])
        if not project["active"]:
            raise PQError("FORBIDDEN", "Project disabled", 403)
        if self.key_id:
            self.manager.auth.authorize({"id": self.key_id}, project, self.scope)
            if self.kind in {"download_image", "public_read"}:
                self.manager.auth.authorize({"id": self.key_id}, project, "browser:interact")

    def set_tab(self, tab_id):
        self.tab_id = tab_id
        self.manager.db.execute("UPDATE jobs SET tab_id=? WHERE id=?", (tab_id, self.id))

    def update(self, status, result=None, error=None):
        try:
            result_json = (
                bounded_json(result, self.manager.settings.max_content_bytes)
                if result is not None
                else None
            )
        except (PQError, ValueError, TypeError):
            if status not in {"failed", "cancelled"}:
                raise
            result_json = None
        try:
            error_json = (
                bounded_json(error, self.manager.settings.max_content_bytes) if error else None
            )
        except (PQError, ValueError, TypeError):
            error_json = json.dumps(
                {
                    "code": str(error.get("code", "INTERNAL_ERROR"))[:64],
                    "message": "Error details exceed configured size limit",
                    "details": {"truncated": True},
                }
            )
        self.status = status
        self.manager.db.execute(
            "UPDATE jobs SET status=?,updated_at=?,result=?,error=? WHERE id=?",
            (
                status,
                time.time(),
                result_json,
                error_json,
                self.id,
            ),
        )

    def progress(self, result):
        self.update(self.status, result)
        self.partial_result = result

    def _human_timeout(self):
        # L’échéance appartient au job ; une reprise ne renouvelle pas ce budget.
        return PQError(
            "TIMEOUT",
            "Human intervention timed out",
            408,
            details={
                "stage": "human_verification",
                "cause": "human_deadline_reached",
                "human_verification": dict(self.human_verification or {}),
            },
        )

    async def wait_for_human(self, tab_id, capture, *, navigation=None):
        self.check_authorization()
        # Resuming an unresolved CAPTCHA must not renew the human-wait budget.
        loop = asyncio.get_running_loop()
        if self.human_deadline is None:
            budget = self.manager.settings.human_timeout_seconds
            self.human_deadline = loop.time() + budget
            started = time.time()
            self.human_verification = {
                "budget_seconds": budget,
                "started_at": started,
                "expires_at": started + budget,
            }
        remaining = self.human_deadline - loop.time()
        if remaining <= 0:
            raise self._human_timeout()
        self.resume.clear()
        previous_partial = self.partial_result
        waiting = {
            "tab_id": tab_id,
            "capture": capture,
            "human_verification": self.human_verification,
        }
        if navigation is not None:
            waiting["navigation"] = navigation
        if self.kind != "search":
            self.partial_result = waiting
        self.update("waiting_for_human", waiting)
        self.manager.events.emit(
            self.project, "challenge.required", job_id=self.id, tab_id=tab_id, scope=self.scope
        )
        try:
            await asyncio.wait_for(self.resume.wait(), remaining)
        except TimeoutError as exc:
            raise self._human_timeout() from exc
        self.check_authorization()
        self.partial_result = previous_partial
        self.update("running")


class Jobs:
    def __init__(self, db, settings, auth, events):
        self.db, self.settings, self.auth, self.events = db, settings, auth, events
        self.active = {}
        self.semaphore = asyncio.Semaphore(db.policy().max_concurrent_jobs)
        db.execute(
            "UPDATE jobs SET status='failed',error=? "
            "WHERE status IN ('queued','running','waiting_for_human')",
            (
                json.dumps(
                    {"code": "BROWSER_CRASHED", "message": "Service restarted; job not replayed"}
                ),
            ),
        )
        db.execute(
            "UPDATE search_cursors SET claimed_job_id=NULL WHERE claimed_job_id IN "
            "(SELECT id FROM jobs WHERE status IN ('failed','cancelled'))"
        )

    def busy(self, project_id):
        return any(job.project["id"] == project_id for job in self.active.values())

    def submit(
        self,
        project,
        key_id,
        kind,
        scope,
        operation,
        *,
        idempotency_key=None,
        payload=None,
        reserve=None,
        tab_id=None,
        request_id=None,
        total_timeout=None,
    ):
        now = time.time()
        if kind == "search" and isinstance(payload, dict):
            # Preserve hashes of unfiltered requests created before these fields existed.
            payload = dict(payload)
            if payload.get("region") is None:
                payload.pop("region", None)
            if payload.get("time_range", "any") == "any":
                payload.pop("time_range", None)
        payload_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        if idempotency_key is not None:
            record = self.db.one(
                "SELECT * FROM search_idempotency WHERE project_id=? AND key_id=? "
                "AND token_hash=? AND expires_at>?",
                (project["id"], key_id, digest(idempotency_key), now),
            )
            if record:
                if record["payload_hash"] != payload_hash:
                    raise PQError(
                        "CONFLICT", "Idempotency-Key already used with another payload", 409
                    )
                row = self.get(project, record["job_id"])
                return {
                    "job_id": row["id"],
                    "status": row["status"],
                    "url": f"/v1/projects/{project['slug']}/jobs/{row['id']}",
                    "idempotency_replayed": True,
                    "tab_id": row["tab_id"],
                    "project": project["slug"],
                    "client_id": key_id,
                }
        policy = self.db.policy()
        per_project = sum(job.project["id"] == project["id"] for job in self.active.values())
        if (
            len(self.active) >= policy.max_queued_jobs
            or per_project >= self.db.policy(project).max_queued_jobs
        ):
            raise PQError(
                "RATE_LIMITED",
                "Job queue is full; retry when jobs finish",
                429,
                details={
                    "scope": "job_queue",
                    "cause": "pagequay_queue_capacity",
                    "retry_after_seconds": None,
                    "retry_at": None,
                },
            )
        job = Job(self, project, key_id, kind, scope)
        job.tab_id = tab_id
        job.request_id = request_id
        if total_timeout is not None:
            job.deadline = asyncio.get_running_loop().time() + total_timeout
        if kind == "download_image":
            job.image_request = payload
        job.check_authorization()
        with self.db.conn:
            self.db.conn.execute(
                "INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    job.id,
                    project["id"],
                    key_id,
                    kind,
                    scope,
                    "queued",
                    now,
                    now,
                    None,
                    None,
                    tab_id,
                ),
            )
            self.db.conn.execute("INSERT INTO job_correlation VALUES (?,?)", (job.id, request_id))
            if reserve is not None:
                reserve(job)
            if idempotency_key is not None:
                self.db.conn.execute(
                    "INSERT OR REPLACE INTO search_idempotency VALUES (?,?,?,?,?,?)",
                    (
                        project["id"],
                        key_id,
                        digest(idempotency_key),
                        payload_hash,
                        job.id,
                        now + 86400,
                    ),
                )
        self.active[job.id] = job
        job.task = asyncio.create_task(self.run(job, operation))
        job.task.add_done_callback(lambda task: self._cancelled_before_start(job, task))
        self.db.audit("job." + kind, project["id"], key_id or "admin", details=job.audit_details())
        return {
            "job_id": job.id,
            "status": "queued",
            "tab_id": job.tab_id,
            "project": project["slug"],
            "client_id": key_id,
            "url": f"/v1/projects/{project['slug']}/jobs/{job.id}",
        }

    def _cancelled_before_start(self, job, task):
        # A task cancelled before its first instruction never executes run()'s finally.
        if task.cancelled() and job.id in self.active:
            job.cleanup_verified = True
            job.update(
                "cancelled",
                result=job.partial_result,
                error=self.image_error(
                    job, {"code": "IMAGE_CANCELLED", "message": "Cancelled before startup"}
                ),
            )
            self.db.execute(
                "UPDATE search_cursors SET claimed_job_id=NULL WHERE claimed_job_id=?", (job.id,)
            )
            self.events.emit(job.project, "job.failed", job_id=job.id, scope=job.scope)
            self.db.audit(
                "job.cancelled",
                job.project["id"],
                job.key_id or "admin",
                details=job.audit_details(),
            )
            self.active.pop(job.id, None)

    async def monitor(self, job):
        while True:
            await asyncio.sleep(0.5)
            try:
                job.check_authorization()
            except PQError:
                job.cancel_reason = "authorization_revoked"
                job.task.cancel()
                return

    async def run(self, job, operation):
        started = None
        monitor = asyncio.create_task(self.monitor(job))
        try:
            async with asyncio.timeout_at(job.deadline), self.semaphore:
                started = time.perf_counter()
                job.check_authorization()
                job.update("running")
                self.events.emit(job.project, "job.started", job_id=job.id, scope=job.scope)
                # Human waiting has its own deadline; bounded total task lifetime as well.
                result = await asyncio.wait_for(
                    operation(job),
                    self.settings.job_timeout_seconds + self.settings.human_timeout_seconds,
                )
                job.check_authorization()
                job.update("completed", result)
                self.events.emit(job.project, "job.completed", job_id=job.id, scope=job.scope)
        except asyncio.CancelledError:
            self.fail(job, "cancelled", {"code": "IMAGE_CANCELLED", "message": "Cancelled"})
            self.events.emit(job.project, "job.failed", job_id=job.id, scope=job.scope)
        except (PQError, TimeoutError, PlaywrightError) as exc:
            if isinstance(exc, PQError):
                error = {"code": exc.code, "message": exc.message}
                if exc.details is not None:
                    error["details"] = exc.details
            else:
                error = {
                    "code": "TIMEOUT"
                    if isinstance(exc, (TimeoutError, PlaywrightTimeout))
                    else "BROWSER_CRASHED",
                    "message": "Browser operation failed",
                }
            self.fail(job, "failed", error)
            self.events.emit(job.project, "job.failed", job_id=job.id, scope=job.scope)
        except Exception:
            self.fail(job, "failed", {"code": "INTERNAL_ERROR", "message": "Operation failed"})
            self.events.emit(job.project, "job.failed", job_id=job.id, scope=job.scope)
        finally:
            if started is not None:
                job.duration_ms = round((time.perf_counter() - started) * 1000, 3)
            if job.status == "completed":
                self.db.execute(
                    "UPDATE search_cursors SET state='{}' WHERE claimed_job_id=?", (job.id,)
                )
            if job.status in {"failed", "cancelled"}:
                self.db.execute(
                    "UPDATE search_cursors SET claimed_job_id=NULL WHERE claimed_job_id=?",
                    (job.id,),
                )
            self.db.audit(
                "job." + job.status,
                job.project["id"],
                job.key_id or "admin",
                "error" if job.status == "failed" else "ok",
                details=job.audit_details(),
            )
            monitor.cancel()
            with suppress(asyncio.CancelledError):
                await monitor
            self.active.pop(job.id, None)

    def fail(self, job, status, error):
        # Record terminal state only after attempting to remove unpublished output.
        if job.uncommitted_artifact:
            artifact_id = job.uncommitted_artifact
            try:
                self.db.execute(
                    "DELETE FROM artifacts WHERE id=? AND project_id=?",
                    (artifact_id, job.project["id"]),
                )
                (self.db.root / "artifacts" / artifact_id).unlink(missing_ok=True)
                job.uncommitted_artifact = None
            except Exception:
                job.cleanup_verified = False
                error = {
                    "code": "IMAGE_CLEANUP_FAILED",
                    "message": "Unpublished artifact removal could not be confirmed",
                    "details": {
                        "stage": "cleanup",
                        "cause": "artifact_removal_unconfirmed",
                        "retryable": False,
                        "artifact_id": artifact_id,
                        "previous_error": error,
                        "partial_artifact": "unknown",
                    },
                }
        job.update(status, result=job.partial_result, error=self.image_error(job, error))

    @staticmethod
    def image_error(job, error):
        if job.kind != "download_image":
            return None if error["code"] == "IMAGE_CANCELLED" else error
        from . import __version__
        from .navigation import utc_now

        details = {
            "stage": "queue" if job.status == "queued" else "acquisition",
            "cause": "total_deadline" if error["code"] == "TIMEOUT" else "unknown",
            "retryable": error["code"] == "TIMEOUT",
            "request_id": job.request_id,
            "job_id": job.id,
            "tab_id": job.tab_id,
            "observed_at": utc_now(),
            "version": __version__,
            "command": {
                "method": "POST",
                "path": f"/v1/projects/{job.project['slug']}/download_image",
                "body": job.image_request,
            },
            "requested_url": (job.image_request or {}).get("url"),
            "expected_url": (job.image_request or {}).get("expected_url"),
            "expected": "complete original binary image; exact approved final URL",
            "observed": error["code"],
            "partial_artifact": False,
        }
        details.update(error.get("details", {}))
        if job.image_failure and job.image_failure["code"] != error["code"]:
            details.setdefault("previous_error", job.image_failure)
        if error["code"] == "IMAGE_CANCELLED":
            details.update(cause=job.cancel_reason, retryable=False)
            if job.status == "waiting_for_human":
                details["stage"] = "human_verification"
        details["cleanup_verified"] = (
            job.cleanup_verified or job.status == "queued"
        ) and details.get("cleanup_verified", True)
        if error["code"] == "TIMEOUT":
            if job.status == "waiting_for_human":
                error["code"] = "HUMAN_REQUIRED_TIMEOUT"
                details.update(
                    stage="human_verification",
                    cause="total_deadline_waiting_for_human",
                    retryable=False,
                )
            else:
                error["code"] = "IMAGE_TIMEOUT"
            details["observed"] = error["code"]
        return {**error, "details": details}

    def get(self, project, job_id):
        row = self.db.one("SELECT * FROM jobs WHERE id=? AND project_id=?", (job_id, project["id"]))
        if not row:
            raise PQError("NOT_FOUND", "Job not found in this project", 404)
        for field in ("result", "error"):
            row[field] = json.loads(row[field]) if row[field] else None
        correlation = self.db.one(
            "SELECT request_id FROM job_correlation WHERE job_id=?", (job_id,)
        )
        row.update(
            project=project["slug"],
            client_id=row["key_id"],
            request_id=correlation["request_id"] if correlation else None,
        )
        return row

    def cancel(self, project, job_id):
        self.get(project, job_id)
        if job_id in self.active:
            self.active[job_id].cancel_reason = "client_cancel"
            if not self.active[job_id].task.cancelling():
                self.active[job_id].task.cancel()

    def resume(self, project, job_id):
        self.get(project, job_id)
        job = self.active.get(job_id)
        if not job or job.status != "waiting_for_human":
            raise PQError("CONFLICT", "Job is not waiting for human intervention", 409)
        job.resume.set()

    async def shutdown(self):
        for job in self.active.values():
            job.cancel_reason = "service_shutdown"
        tasks = [job.task for job in self.active.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
