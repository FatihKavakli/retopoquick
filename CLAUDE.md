# Project notes

## Learned conventions

- Code map lives in `graphify-out/graph.json` (AST only, docs not included). Before reading source to find where something is, its callers or file relationships, run `graphify query "<question>"` (or `graphify explain "<symbol>"`, `graphify path "A" "B"`) from this folder, then Read only the files and lines it points to.
- After changing code, run `graphify update .` from this folder to refresh the graph (no LLM, a few seconds).
