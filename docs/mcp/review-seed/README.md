# Reviewer sample data (Gusan connector)
`review-seed.sql` gives the reviewer account `review@aibuben.xyz` six fictional "Bluefin" meetings and one usage row, so the test prompts in `docs/mcp/submission-pack.md` §3 have answers. `python make_seed.py` (stdlib only) regenerates and checks it; never edit the SQL by hand.
It writes to the live database: don't run it without the founder's OK.
Create `review@aibuben.xyz` first (email and password, confirmed). The script stops if the account is missing, and it replaces that account's earlier rows, so it can be run again.
Run it as service role: paste `review-seed.sql` into the Supabase SQL editor, or send it with the MCP `execute_sql` tool.
