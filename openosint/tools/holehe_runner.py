"""Runs chosen holehe checks. Started by ``search_email`` with holehe's own Python; nothing imports it.

    python holehe_runner.py EMAIL [SERVICE ...]      (no service: every module)

holehe's own command line cannot choose modules, updates itself, and prints "not used" for a site that
only refused the request. This prints one JSON list on its last line, with exactly one row per service:
registered, not_registered or not_checked.
"""

import sys

if __name__ == "__main__":  # Python puts this file's directory first; holehe must not import from OpenOSINT
    sys.path[:] = [p for p in sys.path if p != __file__.replace("\\", "/").rpartition("/")[0]]

import asyncio
import json

REQUEST_TIMEOUT_SECONDS = 10  # holehe's own default

# These two modules read every answer but a 200 as "no account". Only this status really means it.
NO_ACCOUNT_STATUS = {"gravatar": 404, "office365": 302}


def says_free(response):
    """xvideos: only ``"result": true`` means that the address is free; "too fast" is also a 200."""
    try:
        return response.json()["result"] is True
    except (ValueError, KeyError, TypeError):
        return False


def verdict(service, row, responses):
    """``(result, reason)`` from a module's last row and the HTTP responses it was given."""
    statuses = [response.status_code for response in responses]
    meant = NO_ACCOUNT_STATUS.get(service)
    refused = [s for s in statuses if s >= 400 and s != meant]
    if refused:
        return "not_checked", f"HTTP {refused[0]}"
    if not row:
        return "not_checked", "no answer"
    if row.get("rateLimit") or row.get("error") or row.get("exists") is None:
        return "not_checked", "no usable answer"
    if row["exists"]:
        return "registered", ""
    if meant and statuses[-1:] != [meant]:
        return "not_checked", f"HTTP {statuses[-1]}" if statuses else "no answer"
    if service == "xvideos" and not (responses and says_free(responses[-1])):
        return "not_checked", "no usable answer"
    return "not_registered", ""


async def run_check(check, email):
    import httpx

    service, responses, rows = check.__name__, [], []

    async def keep(response):
        responses.append(response)

    try:
        hooks = {"response": [keep]}
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, event_hooks=hooks) as client:
            await check(email, client, rows)
        row = rows[-1] if rows else {}
        result, reason = verdict(service, row, responses)
    except Exception as exc:  # one broken module must not stop the others
        row, (result, reason) = {}, verdict(service, {}, responses)
        reason = reason if reason.startswith("HTTP") else type(exc).__name__
    others = row.get("others") or {}
    details = [row.get("emailrecovery"), row.get("phoneNumber"), others.get("FullName")]
    return {
        "service": service,
        "domain": row.get("domain") or service,
        "result": result,
        "reason": reason,
        "details": " / ".join(str(d) for d in details if d) if result == "registered" else "",
    }


async def run(email, services):
    from holehe.core import get_functions, import_submodules

    checks = {check.__name__: check for check in get_functions(import_submodules("holehe.modules"))}
    chosen = [checks[s] for s in services if s in checks] if services else list(checks.values())
    missing = [
        {"service": s, "domain": s, "result": "not_checked", "reason": "not in the installed holehe", "details": ""}
        for s in services
        if s not in checks
    ]
    return [*await asyncio.gather(*(run_check(check, email) for check in chosen)), *missing]


if __name__ == "__main__":
    try:
        import holehe  # noqa: F401
    except ImportError:
        sys.exit("this Python has no holehe")
    print("\n" + json.dumps(asyncio.run(run(sys.argv[1], sys.argv[2:]))))
