import asyncio
import base64
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
import httpx

_SHARED_HTTP_CLIENT = httpx.Client(
    timeout=30.0,
    limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
)


class _CircuitBreaker:
    """Thread-safe circuit breaker guarding Turso HTTP pipeline requests."""

    def __init__(self, failure_threshold: int = 5, cooldown_sec: float = 30.0):
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_sec = max(1.0, float(cooldown_sec))
        self._lock = threading.Lock()
        self._consecutive_failures = 0
        self._opened_at: Optional[float] = None
        self._half_open_in_flight = False

    def allow_request(self) -> bool:
        now = time.monotonic()
        with self._lock:
            if self._opened_at is None:
                return True
            if (now - self._opened_at) >= self.cooldown_sec:
                if not self._half_open_in_flight:
                    self._half_open_in_flight = True
                    return True
                return False
            return False

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_in_flight = False

    def record_failure(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._consecutive_failures += 1
            self._half_open_in_flight = False
            if self._consecutive_failures >= self.failure_threshold or self._opened_at is not None:
                self._opened_at = now

    def state(self) -> Dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if self._opened_at is None:
                status = "closed"
                retry_after = 0.0
            else:
                elapsed = now - self._opened_at
                if elapsed >= self.cooldown_sec:
                    status = "half_open"
                    retry_after = 0.0
                else:
                    status = "open"
                    retry_after = round(self.cooldown_sec - elapsed, 2)
            return {
                "state": status,
                "consecutive_failures": self._consecutive_failures,
                "failure_threshold": self.failure_threshold,
                "cooldown_sec": self.cooldown_sec,
                "retry_after_sec": retry_after,
            }

    def reset(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_in_flight = False


_TURSO_CIRCUIT_BREAKER = _CircuitBreaker(failure_threshold=5, cooldown_sec=30.0)


def get_turso_circuit_state() -> Dict[str, Any]:
    return _TURSO_CIRCUIT_BREAKER.state()


def _to_pipeline_url(db_url: str) -> str:
    url = (db_url or "").strip().rstrip("/")
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://"):]
    elif url.startswith("wss://"):
        url = "https://" + url[len("wss://"):]
    elif url.startswith("ws://"):
        url = "http://" + url[len("ws://"):]
    if not url.endswith("/v2/pipeline"):
        url = f"{url}/v2/pipeline"
    return url


def _encode_arg(v: Any) -> dict:
    if v is None:
        return {"type": "null"}
    # bool is a subclass of int in Python; check bool first
    if isinstance(v, bool):
        return {"type": "integer", "value": "1" if v else "0"}
    if isinstance(v, int):
        return {"type": "integer", "value": str(v)}
    if isinstance(v, float):
        return {"type": "float", "value": v}
    if isinstance(v, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(v)).decode("ascii")}
    return {"type": "text", "value": str(v)}


def _decode_cell(cell: dict) -> Any:
    ctype = cell.get("type")
    if ctype == "null":
        return None
    if ctype == "integer":
        return int(cell["value"])
    if ctype == "float":
        return float(cell["value"])
    if ctype == "text":
        return cell["value"]
    if ctype == "blob":
        return base64.b64decode(cell["base64"])
    return cell.get("value")


def _is_noop_pragma(sql: str) -> bool:
    s = sql.strip().upper()
    if not s.startswith("PRAGMA"):
        return False
    return any(k in s for k in ("JOURNAL_MODE", "BUSY_TIMEOUT"))


def _is_safe_retry_pipeline(requests_list: List[dict]) -> bool:
    """Return True if all execute statements in the pipeline are read-only/idempotent."""
    if not requests_list:
        return False
    for req in requests_list:
        if req.get("type") != "execute":
            continue
        sql = ((req.get("stmt") or {}).get("sql") or "").lstrip().upper()
        if not (sql.startswith("SELECT") or sql.startswith("WITH") or sql.startswith("PRAGMA") or sql.startswith("EXPLAIN")):
            return False
    return True


def _raise_for_turso_error(err_obj: dict) -> None:
    msg = (err_obj or {}).get("message") or "Unknown Turso error"
    code = str((err_obj or {}).get("code") or "").upper()
    if "constraint" in msg.lower() or "CONSTRAINT" in code:
        raise sqlite3.IntegrityError(msg)
    raise sqlite3.OperationalError(msg)


class TursoRow:
    """sqlite3.Row-compatible row object supporting index, column name, keys(), and dict(row)."""

    __slots__ = ("_cols", "_values", "_col_map", "_col_map_lower")

    def __init__(self, cols: Sequence[str], values: Sequence[Any]):
        self._cols = list(cols)
        self._values = list(values)
        self._col_map = {c: i for i, c in enumerate(self._cols)}
        self._col_map_lower = {c.lower(): i for i, c in enumerate(self._cols)}

    def keys(self) -> List[str]:
        return list(self._cols)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        if isinstance(key, str):
            idx = self._col_map.get(key)
            if idx is None:
                idx = self._col_map_lower.get(key.lower())
            if idx is None:
                raise KeyError(f"No item with that key: {key}")
            return self._values[idx]
        raise TypeError(f"Indices must be integers, slices, or strings, not {type(key).__name__}")

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self):
        return iter(self._values)

    def __contains__(self, key: Any) -> bool:
        if not isinstance(key, str):
            return False
        return key in self._col_map or key.lower() in self._col_map_lower

    def __repr__(self) -> str:
        pairs = ", ".join(f"{c}={v!r}" for c, v in zip(self._cols, self._values))
        return f"TursoRow({pairs})"


class TursoCursor:
    def __init__(self, conn: "TursoConnection"):
        self._conn = conn
        self._rows: List[TursoRow] = []
        self._idx: int = 0
        self.lastrowid: Optional[int] = None
        self.rowcount: int = -1
        self.description: Optional[List[Tuple[str, None, None, None, None, None, None]]] = None

    def execute(self, sql: str, params: Iterable[Any] = ()) -> "TursoCursor":
        if _is_noop_pragma(sql):
            self._rows = []
            self._idx = 0
            self.lastrowid = None
            self.rowcount = 0
            self.description = None
            return self

        res = self._conn._send_pipeline([{"type": "execute", "stmt": {"sql": sql, "args": [_encode_arg(p) for p in (params or ())]}}])
        item = res[0]
        if item.get("type") == "error":
            _raise_for_turso_error(item.get("error", {}))

        result = item.get("response", {}).get("result", {})
        cols_meta = result.get("cols") or []
        col_names = [c.get("name") or f"col_{i}" for i, c in enumerate(cols_meta)]
        raw_rows = result.get("rows") or []

        self._rows = [
            TursoRow(col_names, [_decode_cell(cell) for cell in raw_row])
            for raw_row in raw_rows
        ]
        self._idx = 0
        self.description = [(name, None, None, None, None, None, None) for name in col_names] if col_names else None

        last_id = result.get("last_insert_rowid")
        self.lastrowid = int(last_id) if last_id is not None else None
        affected = result.get("affected_row_count")
        self.rowcount = int(affected) if affected is not None else 0
        return self

    def fetchone(self) -> Optional[TursoRow]:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def fetchall(self) -> List[TursoRow]:
        if self._idx >= len(self._rows):
            return []
        rest = self._rows[self._idx:]
        self._idx = len(self._rows)
        return rest

    def close(self) -> None:
        self._rows = []
        self._idx = 0


class TursoConnection:
    def __init__(self, db_url: str, auth_token: str):
        self._pipeline_url = _to_pipeline_url(db_url)
        self._headers = {
            "Authorization": f"Bearer {auth_token.strip()}",
            "Content-Type": "application/json",
        }
        self.row_factory = None

    def _send_pipeline(self, requests_list: List[dict], allow_retry: Optional[bool] = None) -> List[dict]:
        if not _TURSO_CIRCUIT_BREAKER.allow_request():
            raise sqlite3.OperationalError("Turso circuit breaker open (cooldown active)")

        payload = {"requests": list(requests_list) + [{"type": "close"}]}
        can_retry = _is_safe_retry_pipeline(requests_list) if allow_retry is None else bool(allow_retry)
        max_retries = 2 if can_retry else 0
        last_exc: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                resp = _SHARED_HTTP_CLIENT.post(self._pipeline_url, headers=self._headers, json=payload)
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError) as exc:
                last_exc = exc
                if attempt < max_retries:
                    time.sleep(0.2 * (2 ** attempt))
                    continue
                _TURSO_CIRCUIT_BREAKER.record_failure()
                raise
            if resp.status_code in (502, 503, 504) and attempt < max_retries:
                time.sleep(0.2 * (2 ** attempt))
                continue
            if resp.status_code >= 500:
                _TURSO_CIRCUIT_BREAKER.record_failure()
                raise sqlite3.OperationalError(f"Turso HTTP {resp.status_code}: {resp.text[:300]}")
            if resp.status_code >= 400:
                raise sqlite3.OperationalError(f"Turso HTTP {resp.status_code}: {resp.text[:300]}")
            _TURSO_CIRCUIT_BREAKER.record_success()
            data = resp.json()
            return data.get("results") or []
        _TURSO_CIRCUIT_BREAKER.record_failure()
        if last_exc is not None:
            raise last_exc
        return []

    async def execute_pipeline_async(
        self,
        requests_list: List[dict],
        allow_retry: Optional[bool] = None,
    ) -> List[dict]:
        """Non-blocking Hrana pipeline request with shared circuit breaker and backoff."""
        if not _TURSO_CIRCUIT_BREAKER.allow_request():
            raise sqlite3.OperationalError("Turso circuit breaker open (cooldown active)")

        payload = {"requests": list(requests_list) + [{"type": "close"}]}
        can_retry = _is_safe_retry_pipeline(requests_list) if allow_retry is None else bool(allow_retry)
        max_retries = 2 if can_retry else 0
        last_exc: Optional[Exception] = None

        async with httpx.AsyncClient(
            timeout=30.0,
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        ) as client:
            for attempt in range(max_retries + 1):
                try:
                    resp = await client.post(self._pipeline_url, headers=self._headers, json=payload)
                except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError) as exc:
                    last_exc = exc
                    if attempt < max_retries:
                        await asyncio.sleep(0.2 * (2 ** attempt))
                        continue
                    _TURSO_CIRCUIT_BREAKER.record_failure()
                    raise
                if resp.status_code in (502, 503, 504) and attempt < max_retries:
                    await asyncio.sleep(0.2 * (2 ** attempt))
                    continue
                if resp.status_code >= 500:
                    _TURSO_CIRCUIT_BREAKER.record_failure()
                    raise sqlite3.OperationalError(f"Turso HTTP {resp.status_code}: {resp.text[:300]}")
                if resp.status_code >= 400:
                    raise sqlite3.OperationalError(f"Turso HTTP {resp.status_code}: {resp.text[:300]}")
                _TURSO_CIRCUIT_BREAKER.record_success()
                data = resp.json()
                return data.get("results") or []

        _TURSO_CIRCUIT_BREAKER.record_failure()
        if last_exc is not None:
            raise last_exc
        return []

    def cursor(self) -> TursoCursor:
        return TursoCursor(self)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> TursoCursor:
        c = self.cursor()
        c.execute(sql, params)
        return c

    def execute_batch(
        self,
        statements: Sequence[Tuple[str, Iterable[Any]]],
        atomic: bool = False,
    ) -> List[dict]:
        reqs = []
        for sql, params in statements:
            if _is_noop_pragma(sql):
                continue
            reqs.append({
                "type": "execute",
                "stmt": {
                    "sql": sql,
                    "args": [_encode_arg(p) for p in (params or ())],
                },
            })
        if not reqs:
            return []
        if atomic:
            return self.execute_transaction(statements)
        results = self._send_pipeline(reqs)
        for item in results:
            if item.get("type") == "error":
                _raise_for_turso_error(item.get("error", {}))
        return results

    def execute_transaction(
        self,
        statements: Sequence[Tuple[str, Iterable[Any]]],
    ) -> List[dict]:
        """Execute statements atomically via Hrana /v2/pipeline conditional batch with auto-rollback on error."""
        stmts = []
        for sql, params in statements:
            if _is_noop_pragma(sql):
                continue
            stmts.append({
                "sql": sql,
                "args": [_encode_arg(p) for p in (params or ())],
            })
        if not stmts:
            return []

        steps: List[dict] = [{"stmt": {"sql": "BEGIN"}}]
        for idx, stmt in enumerate(stmts, start=1):
            steps.append({
                "condition": {"type": "ok", "step": idx - 1},
                "stmt": stmt,
            })
        commit_idx = len(steps)
        steps.append({
            "condition": {"type": "ok", "step": commit_idx - 1},
            "stmt": {"sql": "COMMIT"},
        })
        steps.append({
            "condition": {"type": "not", "cond": {"type": "ok", "step": commit_idx}},
            "stmt": {"sql": "ROLLBACK"},
        })

        results = self._send_pipeline([{"type": "batch", "batch": {"steps": steps}}], allow_retry=False)
        if not results:
            return []
        item = results[0]
        if item.get("type") == "error":
            _raise_for_turso_error(item.get("error", {}))
        batch_res = (item.get("response") or {}).get("result") or {}
        step_errors = batch_res.get("step_errors") or []
        for err in step_errors:
            if err is not None:
                _raise_for_turso_error(err)
        step_results = batch_res.get("step_results") or []
        # Strip BEGIN (index 0) and COMMIT/ROLLBACK tail
        return step_results[1:1 + len(stmts)]

    def execute_batch_results(self, statements: Sequence[Tuple[str, Iterable[Any]]]) -> List[List[TursoRow]]:
        """Execute multiple SELECT statements in 1 pipeline HTTP call and return decoded TursoRow lists."""
        raw_results = self.execute_batch(statements)
        out: List[List[TursoRow]] = []
        for item in raw_results:
            if item.get("type") != "ok":
                continue
            resp = item.get("response") or {}
            if resp.get("type") != "execute":
                continue
            res_obj = resp.get("result") or {}
            cols_meta = res_obj.get("cols") or []
            col_names = [c.get("name") or f"col_{i}" for i, c in enumerate(cols_meta)]
            raw_rows = res_obj.get("rows") or []
            out.append([
                TursoRow(col_names, [_decode_cell(cell) for cell in raw_row])
                for raw_row in raw_rows
            ])
        return out

    def commit(self) -> None:
        # Stateless Hrana pipeline requests auto-commit
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass
