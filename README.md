# Mandate

A secure enterprise agent platform that lets employees ask questions about a (deliberately) legacy quoting
system and act on it safely: MCP-wrapped legacy access, permission-aware RAG, RBAC/ABAC enforced in code,
LangGraph workflows with human approval, a tamper-evident audit trail, cost tracking and a CI evaluation gate.

> Status: under construction. See [PROGRESS.md](PROGRESS.md). All data is synthetic.

## Quick start

```powershell
Copy-Item .env.example .env   # then edit the change-me values
./tasks.ps1 up                # or: make up
./tasks.ps1 seed              # deterministic synthetic data (--seed 42)
./tasks.ps1 test
./tasks.ps1 eval
```

## License
MIT
