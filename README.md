# shopify-scripttag-check

Check one Shopify store: are your app's **ScriptTags** still loading, and has the merchant turned on your **app embed**?

Shopify stops injecting ScriptTags into online storefronts on **1 March 2027**, across all API versions. Since 1 October 2026, `scriptTagCreate` and `scriptTagUpdate` already return an error. Storefront features loaded through a ScriptTag stop unless the merchant switches on your app embed in the theme editor, and Shopify has said there is no programmatic way to do that for them.

Zero dependencies. Python 3.9+.

```bash
git clone https://github.com/PrajwalSaggurthi/shopify-scripttag-check
cd shopify-scripttag-check
export SHOPIFY_ACCESS_TOKEN=...   # Admin API token for that shop: read_script_tags + read_themes
python3 check.py --shop example.myshopify.com --app-name my-app --embed-handle my-embed --api-key YOUR_CLIENT_ID
```

It reads the shop's ScriptTags and the main theme's `config/settings_data.json` through the Admin GraphQL API (the same queries Shopify's own `shopify_app` gem uses), handles the `/* */` comment header and preset-style settings files, and prints one status:

| Status | Meaning |
|---|---|
| `migrated_clean` | embed on, no ScriptTags left |
| `ready_to_cleanup` | embed on, ScriptTags still there |
| `embed_off` | merchant turned the embed on once, then off |
| `needs_activation` | embed never turned on, ScriptTags still loading |
| `no_tags_no_embed` | nothing of yours loads |
| `missing_scope` / `auth_failed` / `frozen_or_closed` / `error` | can't check |

With `--api-key` it also prints the theme-editor activation deep link for that shop. The token is read from the environment only and is masked in all output. Nothing is changed in the store.

## Full kit

This free edition checks one shop at a time. The [Shopify ScriptTag to App Embed Migration Kit](https://saggurthi4.gumroad.com/l/shopify-scripttag-app-embed) adds:

- an audit of every installed shop with CSV and HTML reports
- a ready theme app extension (app embed block) with a double-load guard for the overlap period
- activation links and three merchant email templates per shop
- a cleanup command that is a dry run by default and deletes ScriptTags only after a live re-check shows the embed on
- a week-by-week playbook to March 2027

## Limits

Reads the main theme only. Shopify said it may revisit the timeline in January 2027, so check the changelog. Independent project, not affiliated with or endorsed by Shopify.

MIT licensed.

## Other dated API shutdowns

The [API Sunset Tracker](https://prajwalsaggurthi.github.io/api-sunset-tracker/) lists every dated shutdown we track (OpenAI, Google, Shopify, Apple, Microsoft), each with its vendor source and a free scanner.
