# Used by MCP directories (e.g. Glama) to boot the server for inspection.
# The server starts and answers introspection without any API key; an
# ANTHROPIC_API_KEY or OPENAI_API_KEY is only required to actually run tests.
FROM python:3.12-slim

RUN pip install --no-cache-dir crowd-test-mcp

ENTRYPOINT ["crowd-test-mcp"]
