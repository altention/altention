"""Connectors: one package per AI terminal tool, holding everything that knows what that tool looks like
(DESIGN 5.1). The core and the Discord bot ask a connector; they do not read screens, conversation files or
hook payloads themselves.
What a connector puts on the event that ends a turn (its "Stop"), for the bot's footer and nothing tool-specific
after it (C-177, instance docs/refactor/c177-design.md):
- `dc_turn_info`: {"model": the name people know it by, "model_id": the model as the tool names it (its form the
  connector's own, for logs only), "reasoning": how hard the turn reasoned, the tool's own word for it ("high",
  "off", …)}. Every key may be missing; a value is a non-empty string. Missing or {}: the footer says nothing of
  it, never a guess or a default. An event that already has it (an adapter that writes Claude Code's hooks for
  another tool) keeps it as it is."""
