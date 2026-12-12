"""Exercise the local Bifrost gateway and remove the temporary virtual key."""

import base64
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

KEYS = "/api/governance/virtual-keys"
CHAT = "/v1/chat/completions"
PROVIDER = "vibe-mock"
MODELS = ("gpt-4o-mini", "gpt-4.1-mini")
ANSWER = "Cogito mock upstream replied."


def request(origin, path, *, status, headers=None, payload=None, method=None):
    options = dict(headers or {})
    body = None
    if payload is not None:
        options["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    req = Request(origin + path, data=body, headers=options, method=method)
    try:
        response = urlopen(req, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        if response.status not in status:
            data = response.read().decode()
            if headers and headers.get("Authorization"):
                data = data.replace(headers["Authorization"].split(" ", 1)[-1], "[redacted]")
            raise RuntimeError(f"{req.get_method()} {path}: HTTP {response.status}, expected {status}: {data[:300]}")
        data = response.read().decode()
        return json.loads(data) if data and response.headers.get_content_type() == "application/json" else data


def wait_for_tokens(origin, virtual_auth, expected):
    for _ in range(40):
        quota = request(origin, KEYS + "/quota", status=(200,), headers=virtual_auth)
        rate = quota["rate_limit"]
        if rate["token_current_usage"] >= expected:
            return rate
        time.sleep(0.25)
    raise RuntimeError(f"The quota endpoint did not report {expected} tokens.")


def main():
    settings = dict(
        line.strip().split("=", 1)
        for line in Path(__file__).with_name(".env").read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    settings.update(os.environ)
    origin = f"http://127.0.0.1:{int(settings.get('BIFROST_PILOT_PORT', '18080'))}"
    auth_value = f"{settings['BIFROST_ADMIN_USERNAME']}:{settings['BIFROST_ADMIN_PASSWORD']}"
    admin = {"Authorization": "Bearer " + base64.b64encode(auth_value.encode()).decode()}
    chat = {"model": f"{PROVIDER}/{MODELS[0]}", "messages": [{"role": "user", "content": "Smoke test."}]}

    request(origin, "/health", status=(200,))
    request(origin, KEYS, status=(401, 403))
    request(origin, CHAT, status=(401, 403), payload=chat)
    provider_keys = request(origin, f"/api/providers/{PROVIDER}/keys", status=(200,), headers=admin)
    provider_key = next(key["id"] for key in provider_keys["keys"] if key["name"] == "vibe-mock-key")

    created = request(origin, KEYS, status=(200, 201), headers=admin, payload={
        "name": f"cogito-smoke-{uuid4().hex}",
        "is_active": True,
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        "disable_content_logging": True,
        "provider_configs": [{"provider": PROVIDER, "allowed_models": list(MODELS), "key_ids": [provider_key]}],
        "rate_limit": {"token_max_limit": 20, "token_reset_duration": "1h"},
    })["virtual_key"]
    virtual_auth = {"Authorization": "Bearer " + created["value"]}

    try:
        request(origin, KEYS, status=(401, 403), headers=virtual_auth)
        request(origin, CHAT, status=(403,), headers=virtual_auth, payload={**chat, "model": f"{PROVIDER}/forbidden"})
        reply = request(origin, CHAT, status=(200,), headers=virtual_auth, payload=chat)
        if reply["choices"][0]["message"]["content"] != ANSWER or reply["usage"]["total_tokens"] != 15:
            raise RuntimeError("Unexpected mock completion or token usage.")
        wait_for_tokens(origin, virtual_auth, 15)

        stream = request(origin, CHAT, status=(200,), headers=virtual_auth, payload={
            **chat, "model": f"{PROVIDER}/{MODELS[1]}", "stream": True, "stream_options": {"include_usage": True},
        })
        if ANSWER not in stream or "data: [DONE]" not in stream:
            raise RuntimeError("The mock stream did not deliver the expected completion and terminator.")
        rate = wait_for_tokens(origin, virtual_auth, 30)
        if rate["token_max_limit"] != 20 or rate["token_reset_duration"] != "1h":
            raise RuntimeError("Unexpected token quota configuration.")
        request(origin, CHAT, status=(429,), headers=virtual_auth, payload=chat)
    finally:
        request(origin, f"{KEYS}/{created['id']}", status=(200, 204), headers=admin, method="DELETE")

    print(f"HTTP auth, model allowlist, completion, SSE and shared token quota passed ({provider_key}).")


if __name__ == "__main__":
    main()
