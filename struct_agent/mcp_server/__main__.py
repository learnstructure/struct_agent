"""``python -m struct_agent.mcp_server --toolset <name> --work-dir <folder>``: the MCP server over stdio."""

import sys

from .server import main

sys.exit(main())
