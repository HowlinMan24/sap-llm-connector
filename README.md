# sap-llm-connector

Small set of scripts that pull data out of an on-premise SAP system (S/4HANA
and/or BW-on-HANA) and hand a summarized version to a local LLM (via
[Ollama](https://ollama.com)) for analysis — built so no SAP data ever
leaves the network, since everything runs against a local or on-prem model.

## Why this exists

Most "SAP + AI" write-ups assume a cloud LLM. This is the on-prem version:
connect to SAP over RFC/BAPI or HANA SQL, do the actual math in pandas
first, and only send a small, already-summarized result to the model.
LLMs are unreliable at arithmetic over large tables, so the pattern here is
always **aggregate first, prompt second**:

```
SAP (BAPI / HANA SQL) → pandas (aggregate/filter) → Ollama prompt → LLM insight
```

## What's here

| File | What it does |
|---|---|
| `sap_to_ollama.py` | Pulls cost center master data via `BAPI_COSTCENTER_GETLIST`, aggregates by country/department, sends a summary to Ollama for a structured read on the org. |
| `sap_users_to_ollama.py` | Pulls SAP user accounts via `BAPI_USER_GETLIST` / `BAPI_USER_GET_DETAIL`, flags never-logged-in accounts, asks the LLM for security hygiene suggestions. |
| `hana_to_ollama.py` | Queries `_SYS_BIC` (BW-on-HANA calculation views) directly over SQL and asks the LLM to characterize the BW landscape. |
| `hana_chat.py` | Interactive loop: loads a handful of HANA views into a context block once, then answers free-form questions against that live data — with timing instrumentation for every step (connect, each query, time-to-first-token). |
| `test_connection.py` | Minimal `RFC_PING` sanity check before doing anything real. |
| `test_ollama.py` | Minimal Ollama reachability check. |

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in your own SAP/HANA/Ollama details
python test_connection.py   # confirm SAP RFC reachability
python test_ollama.py       # confirm Ollama reachability
```

`pyrfc` needs the SAP NWRFC SDK installed separately (SAP Note 2573790) —
see the comment block in `requirements.txt`. Note that `pyrfc` itself is
effectively archived/unmaintained upstream; if starting fresh today it's
worth evaluating alternatives before committing to it.

## Design notes

- **Read-only, always.** Every script only calls read BAPIs / SELECTs —
  never a write BAPI. The LLM never gets write access to SAP.
- **Controlled BAPIs only**, not `RFC_READ_TABLE` — using `RFC_READ_TABLE`
  freely bypasses normal SAP authorization checks on a table-by-table
  basis, which defeats the point of connecting through a named user's
  authorizations in the first place.
- **Aggregate before prompting.** Every script does its grouping/counting
  in pandas and only sends the small summarized result (usually a CSV
  block a few hundred tokens long) to the model — not raw table dumps.
- **Example names only.** The calculation views in `hana_chat.py` are made
  up. Point them at your own views before running it.
- **Env-var everything.** No credentials or hostnames are hardcoded
  anywhere; `.env` is gitignored.
