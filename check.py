#!/usr/bin/env python3
"""Check one Shopify store: are your app's ScriptTags still loading, and is your app embed on?

Usage:
  export SHOPIFY_ACCESS_TOKEN=shpat_...   # Admin API token for that shop (read_script_tags, read_themes)
  python3 check.py --shop example.myshopify.com --app-name my-app --embed-handle my-embed [--src-match cdn.example.com]
"""

from __future__ import annotations

import argparse
import os
import sys

from scripttag_check.audit import audit_shop, format_check_embed_report
from scripttag_check.transport import (
    DEFAULT_API_VERSION,
    InvalidShopDomainError,
    ShopifyGraphQLClient,
    mask_token,
    validate_shop_domain,
)

FULL_KIT_URL = "https://saggurthi4.gumroad.com/l/shopify-scripttag-app-embed"

NEXT_STEP = {
    "migrated_clean": "Done: the embed is on and no ScriptTags are left.",
    "ready_to_cleanup": "The embed is on; the ScriptTags can be removed (after you confirm the embed works).",
    "embed_off": "The merchant turned your embed on once and then off. Ask them to switch it back on.",
    "needs_activation": "The merchant has never turned on your embed. Send them the activation link before 1 March 2027.",
    "no_tags_no_embed": "Nothing of yours loads on this storefront.",
}


def main(argv=None, transport=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--shop", required=True, help="shop domain, e.g. example.myshopify.com")
    p.add_argument("--app-name", required=True, help="app handle as it appears in shopify://apps/<app-name>/blocks/...")
    p.add_argument("--embed-handle", required=True, help="app embed block handle (filename without .liquid)")
    p.add_argument("--src-match", default=None, help="only count ScriptTags whose src contains this text")
    p.add_argument("--api-key", default="", help="app API key (client id) to print the activation deep link")
    p.add_argument("--template", default="index", help="theme editor template for the deep link (default: index)")
    p.add_argument("--loose", action="store_true", help="match /blocks/<embed-handle>/ for any app name")
    p.add_argument("--api-version", default=DEFAULT_API_VERSION)
    args = p.parse_args(argv)

    token = os.environ.get("SHOPIFY_ACCESS_TOKEN", "").strip()
    if not token:
        print("Set SHOPIFY_ACCESS_TOKEN in the environment (not on the command line).", file=sys.stderr)
        return 2
    try:
        validate_shop_domain(args.shop)
    except InvalidShopDomainError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    client = ShopifyGraphQLClient(api_version=args.api_version, transport=transport)
    result = audit_shop(
        client=client, shop=args.shop, access_token=token, app_name=args.app_name,
        embed_handle=args.embed_handle, src_match=args.src_match, api_key=args.api_key,
        template=args.template, loose=args.loose,
    )
    print(format_check_embed_report(result, mask_token(token)))
    hint = NEXT_STEP.get(result.status)
    if hint:
        print(f"\nNext step:      {hint}")
    print(
        "\nLite edition: one shop at a time. The full kit audits every installed shop (CSV + HTML),"
        "\nships an app embed scaffold, builds activation links and merchant emails, and removes"
        f"\nScriptTags only after a live re-check: {FULL_KIT_URL}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
