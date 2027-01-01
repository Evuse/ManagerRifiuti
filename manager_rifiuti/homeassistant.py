from __future__ import annotations

import httpx

from .models import Collection


def upload(base_url: str, webhook_id: str, year: int, collections: list[Collection]) -> None:
    try:
        base = httpx.URL(base_url)
    except httpx.InvalidURL:
        base = None
    if not base or base.scheme not in ("http", "https") or not base.host or base.userinfo or base.query or base.fragment:
        raise ValueError("Inserisci l’indirizzo di Home Assistant, ad esempio http://homeassistant.local:8123")
    url = f"{base_url.rstrip('/')}/api/webhook/{webhook_id.strip()}"
    payload = {"year": year, "collections": [item.to_dict() for item in collections]}
    if any(item.day.year != year for item in collections):
        raise ValueError("Le date non corrispondono all’anno del calendario.")
    try:
        # Direct LAN connection avoids macOS system proxy discovery.
        response = httpx.post(url, json=payload, timeout=20, trust_env=False)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ValueError(
            "Connessione non riuscita. Controlla indirizzo, rete locale e certificato."
        ) from exc
    if not response.is_success:
        raise ValueError(f"Home Assistant ha risposto con errore HTTP {response.status_code}.")
    try:
        result = response.json()
    except ValueError:
        result = None
    expected = len({(item.day, item.waste) for item in collections})
    if not isinstance(result, dict) or result.get("ok") is not True or result.get("count") != expected:
        raise ValueError(
            "Invio non confermato. I dati potrebbero essere già salvati. "
            "Usa «Apri calendario Home Assistant» e controlla le date prima di riprovare."
        )
