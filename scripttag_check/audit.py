"""Single-shop storefront ScriptTag + App Embed check (lite edition)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

from scripttag_check.graphql import (
    EmbedDetectionResult,
    ScriptTagNode,
    detect_app_embed,
    fetch_main_theme,
    fetch_script_tags,
    fetch_settings_data_content,
    parse_settings_data_blocks,
)
from scripttag_check.links import build_activation_link
from scripttag_check.transport import (
    InvalidShopDomainError,
    ShopRequestError,
    ShopifyGraphQLClient,
    validate_shop_domain,
)

ALL_STATUSES = (
    "migrated_clean",
    "ready_to_cleanup",
    "embed_off",
    "needs_activation",
    "no_tags_no_embed",
    "missing_scope",
    "auth_failed",
    "frozen_or_closed",
    "error",
)



@dataclass
class AuditResult:
    """Full audit record for a single shop."""

    shop: str
    status: str
    tag_count: Optional[int]
    tag_srcs: str
    display_scopes: str
    theme_name: str
    embed_found: Optional[bool]
    embed_disabled: Optional[bool]
    activation_link: str
    checked_at: str
    tags: List[ScriptTagNode] = field(default_factory=list)
    theme_id: Optional[str] = None
    embed_result: Optional[EmbedDetectionResult] = None
    settings_mode: str = ""
    preset_name: Optional[str] = None
    error_detail: str = ""

    def to_csv_row(self) -> Dict[str, str]:
        """Convert to a CSV-serializable dictionary matching AUDIT_CSV_COLUMNS."""
        return {
            "shop": self.shop,
            "status": self.status,
            "tag_count": "" if self.tag_count is None else str(self.tag_count),
            "tag_srcs": self.tag_srcs,
            "display_scopes": self.display_scopes,
            "theme_name": self.theme_name,
            "embed_found": (
                "" if self.embed_found is None else ("true" if self.embed_found else "false")
            ),
            "embed_disabled": (
                ""
                if self.embed_disabled is None
                else ("true" if self.embed_disabled else "false")
            ),
            "activation_link": self.activation_link,
            "checked_at": self.checked_at,
        }


def _utc_now_iso(now_fn: Optional[Callable[[], datetime]] = None) -> str:
    dt = now_fn() if now_fn else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_activation_link(
    shop: str,
    api_key: str,
    embed_handle: str,
    template: str,
) -> str:
    key = (api_key or os.environ.get("SHOPIFY_API_KEY", "")).strip()
    if not key or not embed_handle:
        return ""
    try:
        return build_activation_link(
            shop=shop,
            api_key=key,
            embed_handle=embed_handle,
            template=template,
        )
    except (InvalidShopDomainError, ValueError):
        return ""


def audit_shop(
    client: ShopifyGraphQLClient,
    shop: str,
    access_token: str,
    app_name: str,
    embed_handle: str,
    src_match: Optional[str] = None,
    api_key: str = "",
    template: str = "index",
    loose: bool = False,
    now_fn: Optional[Callable[[], datetime]] = None,
) -> AuditResult:
    """Run a live ScriptTag + App Embed audit for a single shop."""
    checked_at = _utc_now_iso(now_fn)
    activation_link = _safe_activation_link(shop, api_key, embed_handle, template)

    try:
        validate_shop_domain(shop)
    except InvalidShopDomainError as exc:
        return AuditResult(
            shop=shop,
            status="error",
            tag_count=None,
            tag_srcs="",
            display_scopes="",
            theme_name="",
            embed_found=None,
            embed_disabled=None,
            activation_link="",
            checked_at=checked_at,
            error_detail=str(exc),
        )

    tags: List[ScriptTagNode] = []
    tags_fetched = False
    tag_srcs = ""
    display_scopes = ""

    try:
        tags = fetch_script_tags(client, shop, access_token, src_match=src_match)
        tags_fetched = True
        tag_srcs = ";".join(t.src for t in tags if t.src)
        display_scopes = ";".join(sorted({t.display_scope for t in tags if t.display_scope}))

        theme = fetch_main_theme(client, shop, access_token)
        if theme is None:
            return AuditResult(
                shop=shop,
                status="error",
                tag_count=len(tags),
                tag_srcs=tag_srcs,
                display_scopes=display_scopes,
                theme_name="",
                embed_found=None,
                embed_disabled=None,
                activation_link=activation_link,
                checked_at=checked_at,
                tags=tags,
                error_detail="No MAIN theme found",
            )

        settings_content = fetch_settings_data_content(
            client, shop, access_token, theme.id
        )
        if settings_content is None:
            return AuditResult(
                shop=shop,
                status="error",
                tag_count=len(tags),
                tag_srcs=tag_srcs,
                display_scopes=display_scopes,
                theme_name=theme.name,
                embed_found=None,
                embed_disabled=None,
                activation_link=activation_link,
                checked_at=checked_at,
                tags=tags,
                theme_id=theme.id,
                error_detail="config/settings_data.json not found on MAIN theme",
            )
    except ShopRequestError as exc:
        return AuditResult(
            shop=shop,
            status=exc.shop_status,
            tag_count=len(tags) if tags_fetched else None,
            tag_srcs=tag_srcs,
            display_scopes=display_scopes,
            theme_name="",
            embed_found=None,
            embed_disabled=None,
            activation_link=activation_link,
            checked_at=checked_at,
            tags=tags,
            error_detail=exc.message,
        )

    try:
        blocks, settings_mode, preset_name = parse_settings_data_blocks(settings_content)
    except ValueError as exc:
        return AuditResult(
            shop=shop,
            status="error",
            tag_count=len(tags),
            tag_srcs=tag_srcs,
            display_scopes=display_scopes,
            theme_name=theme.name,
            embed_found=None,
            embed_disabled=None,
            activation_link=activation_link,
            checked_at=checked_at,
            tags=tags,
            theme_id=theme.id,
            error_detail=f"Failed to parse settings_data.json: {exc}",
        )

    embed = detect_app_embed(
        blocks=blocks,
        app_name=app_name,
        embed_handle=embed_handle,
        loose=loose,
    )

    tag_count = len(tags)
    if embed.found and embed.disabled is False:
        status = "migrated_clean" if tag_count == 0 else "ready_to_cleanup"
    elif embed.found and embed.disabled is True:
        status = "embed_off"
    else:
        status = "needs_activation" if tag_count > 0 else "no_tags_no_embed"

    return AuditResult(
        shop=shop,
        status=status,
        tag_count=tag_count,
        tag_srcs=tag_srcs,
        display_scopes=display_scopes,
        theme_name=theme.name,
        embed_found=embed.found,
        embed_disabled=embed.disabled,
        activation_link=activation_link,
        checked_at=checked_at,
        tags=tags,
        theme_id=theme.id,
        embed_result=embed,
        settings_mode=settings_mode,
        preset_name=preset_name,
    )






_STATUS_COLORS = {
    "migrated_clean": "#1a7f37",
    "ready_to_cleanup": "#0969da",
    "embed_off": "#9a6700",
    "needs_activation": "#cf222e",
    "no_tags_no_embed": "#8250df",
    "missing_scope": "#6e7781",
    "auth_failed": "#6e7781",
    "frozen_or_closed": "#6e7781",
    "error": "#a40e26",
}






def _safe(value: object) -> str:
    """Make shop-supplied text safe to print: escape control characters (ESC, C0/C1)."""
    text = "" if value is None else str(value)
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def format_check_embed_report(result: AuditResult, masked_token: str) -> str:
    """Format a verbose single-shop report for support tickets."""
    lines = [
        f"Shop:           {_safe(result.shop)}",
        f"Token:          {masked_token or '<none>'}",
        f"Status:         {result.status}",
        f"Checked At:     {result.checked_at}",
        f"Main Theme:     {_safe(result.theme_name or '<unknown>')} ({_safe(result.theme_id or 'n/a')})",
        f"settings_data:  mode={_safe(result.settings_mode or 'n/a')}"
        + (f" preset={_safe(result.preset_name)}" if result.preset_name else ""),
        f"Embed Found:    {result.embed_found}",
        f"Embed Disabled: {result.embed_disabled}",
    ]
    if result.embed_result and result.embed_result.matches:
        lines.append("Matching Embed Blocks:")
        for m in result.embed_result.matches:
            lines.append(
                f"  - id={_safe(m.block_id)} type={_safe(m.block_type)} disabled={m.disabled}"
            )
    lines.append(
        f"ScriptTags:     {result.tag_count if result.tag_count is not None else 'n/a'}"
    )
    for tag in result.tags:
        lines.append(
            f"  - id={_safe(tag.id)} scope={_safe(tag.display_scope)} src={_safe(tag.src)} created={_safe(tag.created_at)}"
        )
    if result.activation_link:
        lines.append(f"Activation URL: {_safe(result.activation_link)}")
    if result.error_detail:
        lines.append(f"Detail:         {_safe(result.error_detail)}")
    return "\n".join(lines)
