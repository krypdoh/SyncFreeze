import math
import threading
import time

# threading.Timer cannot wait longer than TIMEOUT_MAX (~49 days on Windows).
MAX_PAUSE_MINUTES = int(min(threading.TIMEOUT_MAX, 365 * 24 * 3600) // 60)


def validate_minutes(minutes):
    """Return an error message for an unusable pause duration, else None."""
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
        return "Duration must be a number of minutes."
    if not math.isfinite(minutes):
        return "Duration must be a finite number of minutes."
    if minutes < 0:
        return "Time must be >= 0"
    if minutes > MAX_PAUSE_MINUTES:
        return (
            f"Time must be at most {MAX_PAUSE_MINUTES} minutes "
            "(use 0 to pause indefinitely)"
        )
    return None


class TimerManager:
    """Per-service pause timers.

    Each service id can be paused independently (timed or indefinite). When a
    timed pause expires, ``on_expire_callback(service_id)`` is invoked so the
    app can restart only that service.
    """

    def __init__(self, on_expire_callback):
        """
        Args:
            on_expire_callback: Called with the expired service_id.
        """
        self._lock = threading.Lock()
        self._entries = {}  # service_id -> entry dict
        self._on_expire = on_expire_callback

    def pause(self, service_ids, minutes):
        """Pause each service id for ``minutes`` (0 = indefinitely)."""
        with self._lock:
            for service_id in service_ids:
                self._cancel_entry_timer(service_id)
                entry = {
                    "paused": True,
                    "indefinite": minutes == 0,
                    "expire_time": None,
                    "timer": None,
                }
                if minutes != 0:
                    seconds = minutes * 60
                    entry["expire_time"] = time.time() + seconds
                    timer = threading.Timer(
                        seconds, self._timer_expired, args=(service_id,)
                    )
                    timer.daemon = True
                    entry["timer"] = timer
                    timer.start()
                self._entries[service_id] = entry

    def resume(self, service_ids):
        """Clear pause state for the given service ids."""
        with self._lock:
            for service_id in service_ids:
                self._cancel_entry_timer(service_id)
                self._entries.pop(service_id, None)

    def get_state(self, service_id):
        """Return pause state for one service id."""
        with self._lock:
            return self._state_unlocked(service_id)

    def get_states(self, service_ids=None):
        """Return ``{service_id: state}`` for the given ids (or all known)."""
        with self._lock:
            if service_ids is None:
                service_ids = list(self._entries.keys())
            return {sid: self._state_unlocked(sid) for sid in service_ids}

    def paused_ids(self, service_ids=None):
        """Return the subset of ids that are currently paused."""
        with self._lock:
            if service_ids is None:
                return [
                    sid for sid, entry in self._entries.items() if entry.get("paused")
                ]
            return [
                sid
                for sid in service_ids
                if self._entries.get(sid, {}).get("paused")
            ]

    @property
    def is_paused(self):
        """True if any service is currently paused."""
        with self._lock:
            return any(entry.get("paused") for entry in self._entries.values())

    def is_any_paused(self, service_ids=None):
        with self._lock:
            if service_ids is None:
                return any(entry.get("paused") for entry in self._entries.values())
            return any(
                self._entries.get(sid, {}).get("paused") for sid in service_ids
            )

    def _state_unlocked(self, service_id):
        entry = self._entries.get(service_id)
        if not entry or not entry.get("paused"):
            return {"status": "running", "indefinite": False, "remaining": None}
        if entry.get("indefinite"):
            return {"status": "paused", "indefinite": True, "remaining": None}
        remaining = None
        if entry.get("expire_time"):
            remaining = max(0, entry["expire_time"] - time.time())
        return {"status": "paused", "indefinite": False, "remaining": remaining}

    def _cancel_entry_timer(self, service_id):
        entry = self._entries.get(service_id)
        if entry and entry.get("timer") is not None:
            entry["timer"].cancel()
            entry["timer"] = None

    def _timer_expired(self, service_id):
        with self._lock:
            entry = self._entries.get(service_id)
            if entry is None:
                return
            entry["paused"] = False
            entry["indefinite"] = False
            entry["expire_time"] = None
            entry["timer"] = None
            self._entries.pop(service_id, None)
        self._on_expire(service_id)
