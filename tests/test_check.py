import contextlib
import io
import json
import os
import unittest
from unittest import mock

import check
from scripttag_check.audit import audit_shop
from scripttag_check.graphql import detect_app_embed, parse_settings_data_blocks
from scripttag_check.transport import ShopifyGraphQLClient

TAG = {"id": "gid://shopify/ScriptTag/10", "src": "https://cdn.app/a.js", "displayScope": "ONLINE_STORE",
       "cache": False, "createdAt": "", "updatedAt": ""}
ON = {"current": {"blocks": {"1": {"type": "shopify://apps/my-app/blocks/app-embed/a", "disabled": False}}}}
OFF = {"current": {"blocks": {"1": {"type": "shopify://apps/my-app/blocks/app-embed/a", "disabled": True}}}}
NONE = {"current": {"blocks": {}}}


def fake_transport(tags, settings, http=None):
    def transport(method, url, body, headers, timeout):
        if http:
            return http[0], json.dumps(http[1]).encode()
        q = json.loads(body.decode())["query"]
        if "scriptTags(" in q:
            data = {"scriptTags": {"edges": [{"node": t} for t in tags],
                                   "pageInfo": {"hasNextPage": False, "endCursor": None}}}
        elif "themes(" in q:
            data = {"themes": {"nodes": [{"id": "gid://shopify/OnlineStoreTheme/1", "name": "Dawn"}]}}
        else:
            data = {"theme": {"files": {"nodes": [{"filename": "config/settings_data.json",
                                                    "body": {"content": json.dumps(settings)}}]}}}
        return 200, json.dumps({"data": data}).encode()
    return transport


def run(tags, settings, http=None):
    client = ShopifyGraphQLClient(transport=fake_transport(tags, settings, http), sleep=lambda s: None)
    return audit_shop(client=client, shop="s.myshopify.com", access_token="shpat_secret_1234567890",
                      app_name="my-app", embed_handle="app-embed").status


class StatusTests(unittest.TestCase):
    def test_statuses(self):
        self.assertEqual(run([], ON), "migrated_clean")
        self.assertEqual(run([TAG], ON), "ready_to_cleanup")
        self.assertEqual(run([TAG], OFF), "embed_off")
        self.assertEqual(run([TAG], NONE), "needs_activation")
        self.assertEqual(run([], NONE), "no_tags_no_embed")
        self.assertEqual(run([], NONE, http=(401, {"errors": "Invalid access token"})), "auth_failed")
        self.assertEqual(run([], NONE, http=(403, {"errors": "requires read_themes access scope"})), "missing_scope")
        self.assertEqual(run([], NONE, http=(423, {"errors": "Shop frozen"})), "frozen_or_closed")

    def test_settings_with_comment_header_and_preset(self):
        raw = '/* generated */\n{"current": "Default", "presets": {"Default": {"blocks": {"9": ' \
              '{"type": "shopify://apps/Cool-App/blocks/app-embed/x", "disabled": false}}}}}'
        blocks, mode, preset = parse_settings_data_blocks(raw)
        self.assertEqual((mode, preset), ("preset", "Default"))
        self.assertTrue(detect_app_embed(blocks, app_name="cool-app", embed_handle="app-embed").found)


class CliTests(unittest.TestCase):
    def test_cli_masks_token_and_prints_next_step(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"SHOPIFY_ACCESS_TOKEN": "shpat_secret_1234567890"}), \
                contextlib.redirect_stdout(out):
            code = check.main(["--shop", "s.myshopify.com", "--app-name", "my-app", "--embed-handle", "app-embed"],
                              transport=fake_transport([TAG], NONE))
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertNotIn("shpat_secret_1234567890", text)
        self.assertIn("needs_activation", text)
        self.assertIn("Next step:", text)

    def test_shop_supplied_text_cannot_inject_terminal_escapes(self):
        evil = dict(TAG, src="https://cdn.app/a.js\x1b]8;;http://evil\x07")
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"SHOPIFY_ACCESS_TOKEN": "shpat_secret_1234567890"}), \
                contextlib.redirect_stdout(out):
            check.main(["--shop", "s.myshopify.com", "--app-name", "my-app", "--embed-handle", "app-embed"],
                       transport=fake_transport([evil], NONE))
        self.assertNotIn("\x1b", out.getvalue())
        self.assertIn("\\x1b", out.getvalue())


if __name__ == "__main__":
    unittest.main()
