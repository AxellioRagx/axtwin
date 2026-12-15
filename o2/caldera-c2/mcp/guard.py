#!/usr/bin/env python3
"""Delete-guarded caldera-mcp: expose read + run/author tools, but NOT delete.

caldera-mcp (v0.1.2) registers its tools all-or-nothing with no per-tool toggle,
so we front its FastMCP server and remove the destructive tools before serving
over stdio. Leaves 15 tools: health/list/get (read), create_operation,
set_operation_state, create_ability, create_adversary, update_adversary (run +
author). Drops delete_operation / delete_ability / delete_adversary.

Run by run.sh as the confined service user. See README.md.
"""
import sys

from caldera_mcp.server import mcp

DROP = (
    "caldera_delete_operation",
    "caldera_delete_ability",
    "caldera_delete_adversary",
)

for _name in DROP:
    try:
        mcp.remove_tool(_name)  # synchronous in fastmcp 2.14.x
    except Exception as exc:  # noqa: BLE001 - never fail open on a rename
        print(f"guard: WARNING could not remove {_name}: {exc}", file=sys.stderr)

if __name__ == "__main__":
    mcp.run(transport="stdio")
