"""Request-tagged a..Z| stdout multiplexer and START/DONE banner formatter."""

import contextlib
import contextvars
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple


class BridgeRequestLogFormatter:
    """Multiplexes bridge, REPL, probe, exec, and test stdout with a..Z| tags."""

    SLOT_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    BANNER_PREFIX = "[gemclaw-req #"

    _SEQ_LOCK = threading.Lock()
    _SEQ_COUNTER = 0
    _INSTALL_LOCK = threading.RLock()
    _ACTIVE_CTX: contextvars.ContextVar[Optional[Dict[str, Any]]] = (
        contextvars.ContextVar("wmc_gemclaw_req_ctx", default=None)
    )

    def __init__(self, target_stream: Optional[Any] = None) -> None:
        """Bind underlying unwrapped text stream and per-thread line buffers."""
        base = target_stream if target_stream is not None else sys.stdout
        while isinstance(base, BridgeRequestLogFormatter):
            base = base._target
        self._target = base
        self._lock = threading.RLock()
        self._partials: Dict[Tuple[int, int], str] = {}

    def __getattr__(self, name: str) -> Any:
        """Delegate stream attributes and writelines to the wrapped stream."""
        if name == "writelines":
            return self._writelines
        if name == "raw_stream":
            return self._target
        return getattr(self._target, name)

    @classmethod
    def slot_for_seq(cls, seq: int) -> str:
        """Map 1-based request number seq onto cycling 52-slot letter a..Z."""
        num = int(seq)
        if num < 1:
            raise ValueError(f"Request sequence must be >= 1; got {seq!r}.")
        idx = (num - 1) % len(cls.SLOT_ALPHABET)
        return cls.SLOT_ALPHABET[idx]

    @classmethod
    def allocate_slot(cls) -> Tuple[int, str]:
        """Atomically allocate and return the next monotonic (seq, letter) pair."""
        with cls._SEQ_LOCK:
            cls._SEQ_COUNTER += 1
            seq = cls._SEQ_COUNTER
        return seq, cls.slot_for_seq(seq)

    @classmethod
    def reset_state(
        cls, start_seq: int = 0, restore_stdout: bool = False
    ) -> None:
        """Reset sequence counter, active context, and optional stdout wrapper."""
        with cls._SEQ_LOCK:
            cls._SEQ_COUNTER = max(0, int(start_seq))
        cls._ACTIVE_CTX.set(None)
        if restore_stdout:
            with cls._INSTALL_LOCK:
                if isinstance(sys.stdout, BridgeRequestLogFormatter):
                    sys.stdout.flush()
                    sys.stdout = sys.stdout._target

    @classmethod
    def get_active_context(cls) -> Optional[Dict[str, Any]]:
        """Return active request logging context dict for current flow, or None."""
        return cls._ACTIVE_CTX.get()

    @classmethod
    def format_banner(
        cls,
        phase: str,
        seq: int,
        letter: str,
        action: str,
        detail: str = "",
        duration_sec: Optional[float] = None,
    ) -> str:
        """Format a single-line '[gemclaw-req #N {letter} PHASE ...]' banner."""
        norm_phase = str(phase or "START").strip().upper()
        clean_act = " ".join(str(action or "request").split())
        clean_det = " ".join(str(detail or "").split())
        parts: List[str] = []
        if clean_det:
            parts.append(clean_det)
        if duration_sec is not None:
            parts.append(f"{max(0.0, float(duration_sec)):.2f}s")
        suffix = f" ({', '.join(parts)})" if parts else ""
        return f"[gemclaw-req #{int(seq)} {letter} {norm_phase} {clean_act}{suffix}]"

    @classmethod
    def is_idle_queue_request(
        cls,
        route: str,
        body: Optional[Dict[str, Any]] = None,
        status_code: Optional[int] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Return True when a queue route request is an idle peek or empty claim."""
        clean_route = str(route or "").strip()
        if clean_route not in ("/composer-queue", "/exec-queue"):
            return False
        raw_act = (body or {}).get("action") if isinstance(body, dict) else None
        act = str(raw_act or ("peek" if clean_route == "/exec-queue" else "")).strip().lower()
        if act not in ("peek", "claim"):
            return False
        if status_code is not None and int(status_code) >= 400:
            return False
        if act == "claim" and isinstance(payload, dict) and payload.get("item") is not None:
            return False
        return True

    @classmethod
    def install_stdout(
        cls, stream: Optional[Any] = None
    ) -> "BridgeRequestLogFormatter":
        """Idempotently wrap sys.stdout (or explicit stream) for multiplexing."""
        if stream is not None:
            if isinstance(stream, BridgeRequestLogFormatter):
                return stream
            return cls(stream)
        with cls._INSTALL_LOCK:
            if isinstance(sys.stdout, BridgeRequestLogFormatter):
                return sys.stdout
            wrapped = cls(sys.stdout)
            sys.stdout = wrapped
            return wrapped

    @classmethod
    def begin_scope(
        cls,
        action: str,
        detail: str = "",
        stream: Optional[Any] = None,
        emit_banners: bool = True,
        inherit_existing: bool = True,
        bind_context: bool = True,
    ) -> Dict[str, Any]:
        """Start or inherit a request logging scope and emit optional START."""
        existing = cls.get_active_context()
        if inherit_existing and existing is not None:
            return {
                "inherited": True,
                "seq": existing["seq"],
                "letter": existing["letter"],
                "prefix": existing["prefix"],
                "action": existing["action"],
                "t0": existing["t0"],
                "stream": existing["stream"],
                "emit_banners": False,
                "done": False,
                "token": None,
                "owner_tid": threading.get_ident(),
            }

        wrapper = cls.install_stdout(stream)
        seq, letter = cls.allocate_slot()
        ctx: Dict[str, Any] = {
            "inherited": False,
            "seq": seq,
            "letter": letter,
            "prefix": f"  {letter}| ",
            "action": str(action or "request").strip(),
            "detail": str(detail or "").strip(),
            "t0": time.monotonic(),
            "stream": wrapper,
            "emit_banners": bool(emit_banners),
            "done": False,
            "prev_ctx": existing,
            "token": None,
            "owner_tid": threading.get_ident(),
        }
        if bind_context:
            ctx["token"] = cls._ACTIVE_CTX.set(ctx)
        if emit_banners:
            start_line = cls.format_banner("START", seq, letter, ctx["action"], detail)
            wrapper._write_raw_line(start_line)
        return ctx

    @classmethod
    def end_scope(
        cls,
        ctx: Optional[Dict[str, Any]],
        status: str = "",
        detail: str = "",
    ) -> Optional[str]:
        """Flush buffered lines, restore context, and emit idempotent DONE."""
        if not isinstance(ctx, dict) or ctx.get("done"):
            return None
        ctx["done"] = True
        if ctx.get("inherited"):
            return None

        tok = ctx.get("token")
        if tok is not None:
            if threading.get_ident() == ctx.get("owner_tid"):
                try:
                    cls._ACTIVE_CTX.reset(tok)
                except ValueError:
                    cls._ACTIVE_CTX.set(ctx.get("prev_ctx"))
            elif cls.get_active_context() is ctx:
                cls._ACTIVE_CTX.set(ctx.get("prev_ctx"))

        wrapper = ctx.get("stream")
        seq = int(ctx["seq"])
        letter = str(ctx["letter"])
        if isinstance(wrapper, BridgeRequestLogFormatter):
            wrapper._flush_context_partials(seq, str(ctx["prefix"]))

        if not ctx.get("emit_banners"):
            return None
        dur = max(0.0, time.monotonic() - float(ctx["t0"]))
        clean_status = str(status or "").strip()
        done_act = (
            f"{ctx['action']} -> {clean_status}" if clean_status else str(ctx["action"])
        )
        done_line = cls.format_banner(
            "DONE", seq, letter, done_act, detail=detail, duration_sec=dur
        )
        if isinstance(wrapper, BridgeRequestLogFormatter):
            wrapper._write_raw_line(done_line)
        return done_line

    @classmethod
    @contextlib.contextmanager
    def request_scope(
        cls,
        action: str,
        detail: str = "",
        stream: Optional[Any] = None,
        emit_banners: bool = True,
        inherit_existing: bool = True,
    ) -> Iterator[Dict[str, Any]]:
        """Context manager wrapping an action in START/DONE and a..Z| logs."""
        ctx = cls.begin_scope(
            action=action,
            detail=detail,
            stream=stream,
            emit_banners=emit_banners,
            inherit_existing=inherit_existing,
            bind_context=True,
        )
        try:
            yield ctx
        finally:
            cls.end_scope(
                ctx,
                status=str(ctx.get("status") or ""),
                detail=str(ctx.get("done_detail") or ""),
            )

    @classmethod
    def wrap_callable(
        cls,
        fn: Callable[..., Any],
        ctx: Optional[Dict[str, Any]] = None,
    ) -> Callable[..., Any]:
        """Bind active (or explicit) request context onto fn for worker threads."""
        captured = ctx if ctx is not None else cls.get_active_context()
        if captured is None:
            return fn

        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            tok = cls._ACTIVE_CTX.set(captured)
            tid = threading.get_ident()
            try:
                return fn(*args, **kwargs)
            finally:
                wrapper = captured.get("stream")
                if isinstance(wrapper, BridgeRequestLogFormatter):
                    wrapper._flush_thread_partial(
                        int(captured["seq"]), tid, str(captured["prefix"])
                    )
                cls._ACTIVE_CTX.reset(tok)

        return _wrapped

    def _writelines(self, lines: Any) -> None:
        """Write an iterable of strings through line-buffered prefixing."""
        for item in lines:
            self.write(item)

    def _write_raw_line(self, line: str) -> None:
        """Write a framing banner line atomically at column 0."""
        clean = str(line or "").rstrip("\r\n")
        with self._lock:
            self._target.write(f"{clean}\n")
            self._target.flush()

    def _flush_thread_partial(self, seq: int, tid: int, prefix: str) -> None:
        """Flush an unterminated partial line for (seq, tid) if present."""
        with self._lock:
            rem = self._partials.pop((seq, tid), "")
            if rem:
                clean = rem.rstrip("\r")
                self._target.write(f"{prefix}{clean}\n")
                self._target.flush()

    def _flush_context_partials(self, seq: int, prefix: str) -> None:
        """Flush all remaining thread-buffered partial lines for request seq."""
        with self._lock:
            matching = [key for key in self._partials if key[0] == seq]
            out: List[str] = []
            for key in matching:
                rem = self._partials.pop(key, "")
                if rem:
                    out.append(f"{prefix}{rem.rstrip(chr(13))}\n")
            if out:
                self._target.write("".join(out))
                self._target.flush()

    def write(self, text: str) -> int:
        """Buffer and prefix lines with '  {letter}| ' when a scope is active."""
        if not text:
            return 0
        s = text if isinstance(text, str) else str(text)
        orig_len = len(s)
        ctx = self.get_active_context()
        if ctx is None:
            with self._lock:
                self._target.write(s)
            return orig_len

        key = (int(ctx["seq"]), threading.get_ident())
        prefix = str(ctx["prefix"])
        with self._lock:
            combined = self._partials.get(key, "") + s
            if "\n" not in combined:
                self._partials[key] = combined
                return orig_len
            parts = combined.split("\n")
            complete = parts[: -1]
            tail = parts[-1]
            if tail:
                self._partials[key] = tail
            else:
                self._partials.pop(key, None)
            rendered = "".join(
                f"{prefix}{ln.rstrip(chr(13))}\n" for ln in complete
            )
            self._target.write(rendered)
            self._target.flush()
        return orig_len

    def flush(self) -> None:
        """Flush the wrapped target stream under the stream write lock."""
        with self._lock:
            self._target.flush()
