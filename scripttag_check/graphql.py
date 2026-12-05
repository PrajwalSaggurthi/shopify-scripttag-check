"""Shopify Admin GraphQL queries, mutations, and settings_data.json parsing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from scripttag_check.transport import ShopifyGraphQLClient

SCRIPT_TAGS_QUERY = """query getScriptTags($after: String) {
  scriptTags(first: 250, after: $after) {
    edges {
      node {
        id
        src
        displayScope
        cache
        createdAt
        updatedAt
      }
    }
    pageInfo {
      hasNextPage
      endCursor
    }
  }
}"""

SCRIPT_TAG_DELETE_MUTATION = """mutation scriptTagDelete($id: ID!) {
  scriptTagDelete(id: $id) {
    deletedScriptTagId
    userErrors {
      field
      message
    }
  }
}"""

MAIN_THEME_QUERY = """{
  themes(first: 1, roles: [MAIN]) {
    nodes {
      id
      name
    }
  }
}"""

THEME_FILES_QUERY = """query getFiles($themeId: ID!, $filenames: [String!]!) {
  theme(id: $themeId) {
    files(filenames: $filenames) {
      nodes {
        filename
        body {
          ... on OnlineStoreThemeFileBodyText {
            content
          }
        }
      }
    }
  }
}"""


@dataclass(frozen=True)
class ScriptTagNode:
    """Represents a single Shopify ScriptTag GraphQL node."""

    id: str
    src: str
    display_scope: str
    cache: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ThemeInfo:
    """Represents a Shopify Online Store theme."""

    id: str
    name: str


@dataclass(frozen=True)
class EmbedBlockMatch:
    """A matching app embed block found in settings_data.json."""

    block_id: str
    block_type: str
    disabled: bool


@dataclass(frozen=True)
class EmbedDetectionResult:
    """Result of inspecting settings_data.json for the app embed."""

    found: bool
    disabled: Optional[bool]
    matches: List[EmbedBlockMatch]
    mode: str
    preset_name: Optional[str] = None


def fetch_script_tags(
    client: ShopifyGraphQLClient,
    shop: str,
    access_token: str,
    src_match: Optional[str] = None,
) -> List[ScriptTagNode]:
    """Fetch all ScriptTags for *shop*, paginating through all cursors."""
    tags: List[ScriptTagNode] = []
    after: Optional[str] = None
    seen_cursors = set()

    while True:
        data = client.execute(
            shop,
            access_token,
            SCRIPT_TAGS_QUERY,
            {"after": after},
        )
        conn = data.get("scriptTags") or {}
        edges = conn.get("edges") or []
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            node = edge.get("node") or {}
            if not isinstance(node, dict):
                continue
            src = str(node.get("src") or "")
            if src_match and src_match not in src:
                continue
            tags.append(
                ScriptTagNode(
                    id=str(node.get("id") or ""),
                    src=src,
                    display_scope=str(node.get("displayScope") or ""),
                    cache=bool(node.get("cache", False)),
                    created_at=str(node.get("createdAt") or ""),
                    updated_at=str(node.get("updatedAt") or ""),
                )
            )

        page_info = conn.get("pageInfo") or {}
        has_next = bool(page_info.get("hasNextPage", False))
        end_cursor = page_info.get("endCursor")
        if not has_next or not end_cursor:
            break
        if end_cursor in seen_cursors:
            break
        seen_cursors.add(end_cursor)
        after = str(end_cursor)

    return tags


def fetch_main_theme(
    client: ShopifyGraphQLClient,
    shop: str,
    access_token: str,
) -> Optional[ThemeInfo]:
    """Fetch the MAIN role theme for *shop*, or ``None`` if absent."""
    data = client.execute(shop, access_token, MAIN_THEME_QUERY, {})
    themes = data.get("themes") or {}
    nodes = themes.get("nodes") or []
    if not nodes or not isinstance(nodes[0], dict):
        return None
    node = nodes[0]
    return ThemeInfo(
        id=str(node.get("id") or ""),
        name=str(node.get("name") or ""),
    )


def fetch_settings_data_content(
    client: ShopifyGraphQLClient,
    shop: str,
    access_token: str,
    theme_id: str,
) -> Optional[str]:
    """Fetch ``config/settings_data.json`` text content for *theme_id*."""
    data = client.execute(
        shop,
        access_token,
        THEME_FILES_QUERY,
        {"themeId": theme_id, "filenames": ["config/settings_data.json"]},
    )
    theme = data.get("theme") or {}
    files = theme.get("files") or {}
    nodes = files.get("nodes") or []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("filename") == "config/settings_data.json":
            body = node.get("body") or {}
            if isinstance(body, dict) and "content" in body:
                content = body.get("content")
                return str(content) if content is not None else None
    return None


def strip_leading_json_comments(content: str) -> str:
    """Strip leading BOM, whitespace, and ``/* ... */`` or ``//`` comments before JSON."""
    text = content.lstrip("\ufeff")
    while True:
        text = text.lstrip()
        if text.startswith("/*"):
            end_idx = text.find("*/", 2)
            if end_idx == -1:
                raise ValueError("Unterminated /* */ comment in settings_data.json")
            text = text[end_idx + 2 :]
            continue
        if text.startswith("//"):
            nl_idx = text.find("\n")
            if nl_idx == -1:
                return ""
            text = text[nl_idx + 1 :]
            continue
        break
    return text


def parse_settings_data_blocks(
    content: str,
) -> Tuple[Dict[str, Any], str, Optional[str]]:
    """Parse ``settings_data.json`` and return ``(blocks_dict, mode, preset_name)``.

    Handles both ``current`` as an object with ``blocks`` and ``current`` as a
    preset name string pointing into ``presets[current].blocks``.
    """
    cleaned = strip_leading_json_comments(content)
    if not cleaned:
        raise ValueError("settings_data.json is empty")
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("settings_data.json root must be a JSON object")

    current = data.get("current")
    if isinstance(current, str):
        presets = data.get("presets")
        if isinstance(presets, dict):
            preset_obj = presets.get(current)
            if isinstance(preset_obj, dict):
                blocks = preset_obj.get("blocks")
                return (
                    blocks if isinstance(blocks, dict) else {},
                    "preset",
                    current,
                )
        return ({}, "preset", current)

    if isinstance(current, dict):
        blocks = current.get("blocks")
        return (blocks if isinstance(blocks, dict) else {}, "object", None)

    return ({}, "unknown", None)


def detect_app_embed(
    blocks: Dict[str, Any],
    app_name: str,
    embed_handle: str,
    loose: bool = False,
) -> EmbedDetectionResult:
    """Detect whether an app embed block is present and enabled in *blocks*."""
    strict_re = re.compile(
        rf"(?i:/apps/{re.escape(app_name)})/blocks/{re.escape(embed_handle)}/"
    )
    loose_needle = f"/blocks/{embed_handle}/"

    matches: List[EmbedBlockMatch] = []
    for block_id, block in blocks.items():
        if not isinstance(block, dict):
            continue
        block_type = block.get("type")
        if not isinstance(block_type, str):
            continue
        matched = bool(strict_re.search(block_type))
        if not matched and loose:
            matched = loose_needle in block_type
        if matched:
            matches.append(
                EmbedBlockMatch(
                    block_id=str(block_id),
                    block_type=block_type,
                    disabled=bool(block.get("disabled", False)),
                )
            )

    if not matches:
        return EmbedDetectionResult(
            found=False,
            disabled=None,
            matches=[],
            mode="blocks",
        )

    all_disabled = all(m.disabled for m in matches)
    return EmbedDetectionResult(
        found=True,
        disabled=all_disabled,
        matches=matches,
        mode="blocks",
    )


