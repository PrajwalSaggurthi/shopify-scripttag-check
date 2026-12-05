"""Activation deep link generation (no API calls required)."""

from __future__ import annotations

from urllib.parse import quote

from scripttag_check.transport import validate_shop_domain





def build_activation_link(
    shop: str,
    api_key: str,
    embed_handle: str,
    template: str = "index",
) -> str:
    """Build Shopify's Theme Editor app-embed activation deep link for *shop*."""
    validate_shop_domain(shop)
    clean_key = (api_key or "").strip()
    clean_handle = (embed_handle or "").strip()
    if not clean_key:
        raise ValueError("api_key is required to build an activation link")
    if not clean_handle:
        raise ValueError("embed_handle is required to build an activation link")
    tpl = (template or "index").strip() or "index"
    return (
        f"https://{shop}/admin/themes/current/editor"
        f"?context=apps&template={quote(tpl, safe='')}"
        f"&activateAppId={quote(clean_key, safe='')}/{quote(clean_handle, safe='')}"
    )






