"""Analysis diagnostics and explicitly selected rehearsal operations. Only the director runtime has worker credentials."""
import http.client
import json
import platform
import re
import time
from urllib.parse import urlsplit

STATES = ("disabled", "connecting", "awaiting-authority", "recording", "backoff", "blocked")
OWNERS = ("legacy", "native", "none")
PHASES = ("off", "uci", "ready", "idle", "searching", "stopping", "quitting", "backoff", "failed")


def _fetch(base, path, post=False, payload=None):
    # Use only the configured director, do not follow redirects or inherit proxy credentials.
    url = urlsplit(base)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("Invalid director endpoint")
    protocol = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = protocol(url.hostname, url.port, timeout=22 if payload is not None else 7 if post else 1.5)
    try:
        conn.request("POST" if post else "GET", path, body=json.dumps(payload or {}).encode() if post else None,
                     headers={"Content-Type": "application/json"} if post else {})
        response = conn.getresponse()
        if response.status != 200:
            return response.status, {}
        body = response.read(16385)
        if len(body) > 16384:
            raise ValueError("Invalid response size")
        return response.status, json.loads(body)
    finally:
        conn.close()


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def status(base, fetch=_fetch):
    """Return only known fields. Never pass through a provider's raw error or response."""
    try:
        code, data = fetch(base, "/api/operator/analysis")
        if code == 404:
            return {"state": "unsupported"}
        if code != 200:
            return {"state": "unavailable"}
        if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
                or data.get("publication") not in ("shadow", "native-live") or data.get("localExecutionOwner") not in OWNERS
                or type(data.get("configured")) is not bool or type(data.get("enabled")) is not bool):
            return {"state": "unsupported"}
        if not data["configured"]:
            return {"state": "unconfigured"}
        deep = data.get("deep")
        if not isinstance(deep, dict) or deep.get("state") not in STATES:
            return {"state": "unsupported"}
        result = {"state": deep["state"], "enabled": data["enabled"], "publication": data["publication"], "localOwner": data["localExecutionOwner"]}
        if data.get("liveProvider") in ("sesse", "lichess-cloud", "local-deep", "local-queue"):
            result["liveProvider"] = data["liveProvider"]
        policy = data.get("liveProviderPolicy")
        if policy in ("shadow", "existing-first", "local-first", "local-only"):
            result["livePolicy"] = policy
        if _integer(deep.get("path"), 0, 1):
            result["route"] = ("preferred", "alternate")[deep["path"]]
        if isinstance(deep.get("cursor"), str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,19})", deep["cursor"]):
            result["recordedThrough"] = deep["cursor"]
        engine = deep.get("engine")
        if isinstance(engine, dict) and engine.get("phase") in PHASES:
            result["engine"] = engine["phase"]
            if _integer(engine.get("depth"), 0, 1024):
                result["currentDepth"] = engine["depth"]
        queue = data.get("localRecording")
        queue = queue.get("queue") if isinstance(queue, dict) else None
        if isinstance(queue, dict) and _integer(queue.get("sampledAt"), 0, 2**53 - 1):
            age = int(time.time() * 1000) - queue["sampledAt"]
            if -1000 <= age <= 6000 and all(_integer(queue.get(key), 0, 64) for key in ("demands", "pending")):
                result["queue"] = {key: queue[key] for key in ("demands", "pending")}
                for key, limit in (("oldestWaitMs", 2**53 - 1), ("cachedDepth", 1024), ("currentDepth", 1024)):
                    if _integer(queue.get(key), 0, limit):
                        result["queue"][key] = queue[key]
        sample = data.get("releasedSample")
        if data["enabled"] and isinstance(sample, dict) and _integer(sample.get("depth"), 0, 1024):
            score = sample.get("score")
            if (isinstance(score, dict) and score.get("unit") in ("cp", "mate")
                    and score.get("bound") == "exact" and _integer(score.get("value"), -(2**53-1), 2**53-1)):
                result["releasedSample"] = {"depth": sample["depth"], "unit": score["unit"], "whiteValue": score["value"]}
        return result
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        return {"state": "unavailable"}


def doctor(base, fetch=_fetch):
    observed = status(base, fetch)
    result = {"hostSystem": platform.system(), "hostArchitecture": platform.machine(), "director": observed,
              "workerChecks": [], "verified": False}
    if observed["state"] in ("unsupported", "unavailable", "unconfigured"):
        return result
    try:
        code, data = fetch(base, "/api/operator/analysis/doctor", True)
        if (code != 200 or not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
                or data.get("runtime") != "director" or not isinstance(data.get("routes"), list)
                or not 1 <= len(data["routes"]) <= 2):
            return result
        result["workerChecks"], result["verified"] = checked_routes(data["routes"])
        if isinstance(data.get("localRoutes"), list) and 1 <= len(data["localRoutes"]) <= 2:
            result["localChecks"], result["localVerified"] = checked_routes(data["localRoutes"])
        return result
    except (ValueError, OSError, TypeError, http.client.HTTPException):
        return result


def checked_routes(routes):
    checks, boots = [], set()
    for i, route in enumerate(routes):
        if (not isinstance(route, dict) or not _integer(route.get("path"), i, i)
                or route.get("state") not in ("verified", "unavailable", "identity-mismatch")):
            return [], False
        state = route["state"]
        if state == "verified":
            boot = route.get("workerBootId")
            if not isinstance(boot, str) or not re.fullmatch(r"[\w.-]{1,128}", boot, re.ASCII):
                return [], False
            boots.add(boot)
        check = {"route": ("preferred", "alternate")[i], "state": state}
        if _integer(route.get("maintenance"), 1, 1) and type(route.get("inhibited")) is bool:
            check["maintenance"] = route["maintenance"]
            check["inhibited"] = route["inhibited"]
        if route.get("recording") in ("ready", "inhibited", "failed", "unknown"):
            check["recording"] = route["recording"]
        checks.append(check)
    return checks, all(check["state"] == "verified" for check in checks) and len(boots) == 1

def local_owner(base, target=None, revision=None, fetch=_fetch):
    """Revision is supplied by the caller. Never retry a timed-out transfer."""
    if target is not None and (target not in OWNERS or not _integer(revision, 0, 2**53 - 1)):
        raise ValueError("Invalid target or revision")
    path = "/api/operator/analysis/local-owner"
    try:
        if target is None:
            code, data = fetch(base, path)
        else:
            code, data = fetch(base, path, True, {"target": target, "expectedRevision": revision})
        if code == 404:
            return {"state": "unsupported"}
        if (code != 200 or not isinstance(data, dict) or type(data.get("version")) is not int
                or data["version"] != 1 or data.get("owner") not in OWNERS or "target" not in data
                or data["target"] not in (*OWNERS, None) or not _integer(data.get("revision"), 0, 2**53 - 1)
                or (data["target"] is not None and data["owner"] != "none")):
            return {"state": "unconfirmed"}
        if target is not None and (data["owner"] != target or data["target"] is not None or data["revision"] != revision + 2):
            return {"state": "unconfirmed"}
        result = {"state": "confirmed", "owner": data["owner"], "target": data["target"], "revision": data["revision"]}
        if target is None:
            if type(data.get("rehearsalConfigured")) is not bool:
                return {"state": "unsupported"}
            result["rehearsalConfigured"] = data["rehearsalConfigured"]
        return result
    except (ValueError, OSError, TypeError, http.client.HTTPException):
        return {"state": "unconfirmed"}
