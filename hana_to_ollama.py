"""
SAP HANA SQL → pandas → Ollama
Queries BW reporting objects from _SYS_BIC (read-only) and sends a summary to a local LLM.

Required env vars (add to .env):
  HANA_HOST      — same host as SAP_HOST
  HANA_PORT      — tenant DB port: 3<instance>15 → 30015 for instance 00
  HANA_DB        — name of the tenant database
  HANA_USER      — read-only HANA DB user (ask your SAP Basis team to create one)
  HANA_PASSWORD  — password for that DB user
"""

import os
import sys
import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv(override=True)

HANA_HOST     = os.getenv('HANA_HOST', os.getenv('SAP_HOST'))
HANA_PORT     = int(os.getenv('HANA_PORT', '30015'))
HANA_DB       = os.getenv('HANA_DB')
HANA_USER     = os.getenv('HANA_USER')
HANA_PASSWORD = os.getenv('HANA_PASSWORD')
OLLAMA_HOST  = os.getenv('OLLAMA_HOST', 'http://localhost:11434')
MODEL        = os.getenv('OLLAMA_MODEL', 'llama3.2:3b')

if not HANA_DB or not HANA_USER or not HANA_PASSWORD:
    sys.exit(
        "Set HANA_DB, HANA_USER and HANA_PASSWORD in .env\n"
        "Ask your SAP Basis team to create a read-only HANA DB user if one does not exist yet."
    )

# ── 1. Connect to HANA ────────────────────────────────────────────────────────
try:
    from hdbcli import dbapi
except ImportError:
    sys.exit("Run: pip install hdbcli")

conn = dbapi.connect(
    address=HANA_HOST,
    port=HANA_PORT,
    user=HANA_USER,
    password=HANA_PASSWORD,
    databaseName=HANA_DB,
    encrypt=True,
    sslValidateCertificate=False,   # self-signed cert on on-prem HANA is common
)
print(f"HANA connected ({HANA_HOST}:{HANA_PORT} db={HANA_DB})")

# ── 2. Pull BW reporting objects from _SYS_BIC ───────────────────────────────
# _SYS_BIC contains BW-on-HANA calculation views (InfoCubes, DSOs, queries).
# Any DB user can SELECT from it — no special privilege needed.
SQL_OBJECTS = """
SELECT
    SCHEMA_NAME,
    VIEW_NAME,
    VIEW_TYPE,
    COMMENTS
FROM SYS.VIEWS
WHERE SCHEMA_NAME = '_SYS_BIC'
ORDER BY VIEW_NAME
"""

cursor = conn.cursor()
cursor.execute(SQL_OBJECTS)
cols   = [d[0] for d in cursor.description]
rows   = cursor.fetchall()
df_obj = pd.DataFrame(rows, columns=cols)

# Also pull a quick system health snapshot any user can see
SQL_DB = "SELECT SYSTEM_ID, DATABASE_NAME, HOST, VERSION, USAGE FROM SYS.M_DATABASE"
cursor.execute(SQL_DB)
db_info = cursor.fetchone()

SQL_DISK = """
SELECT
    HOST,
    USAGE_TYPE,
    ROUND(FILE_SIZE  / 1073741824.0, 2) AS FILE_GB,
    ROUND(USED_SIZE  / 1073741824.0, 2) AS USED_GB
FROM SYS.M_DISK_USAGE
ORDER BY USED_SIZE DESC
"""
cursor.execute(SQL_DISK)
disk_cols = [d[0] for d in cursor.description]
disk_rows = cursor.fetchall()
df_disk   = pd.DataFrame(disk_rows, columns=disk_cols)

cursor.close()
conn.close()

# ── 3. Aggregate with pandas ──────────────────────────────────────────────────
by_type = (
    df_obj.groupby('VIEW_TYPE')['VIEW_NAME']
    .count()
    .sort_values(ascending=False)
    .rename('count')
)

# Try to categorise BW view names by prefix convention
def bw_category(name: str) -> str:
    n = name.upper()
    if '/BIC/' in n:
        return 'Custom InfoProvider'
    if '/BI0/' in n:
        return 'SAP standard InfoProvider'
    if '/BEX/' in n or '/BW/' in n:
        return 'BEx Query'
    return 'Other'

df_obj['bw_category'] = df_obj['VIEW_NAME'].apply(bw_category)
by_category = df_obj.groupby('bw_category')['VIEW_NAME'].count().sort_values(ascending=False)

db_sid     = db_info[0] if db_info else 'unknown'
db_name    = db_info[1] if db_info else 'unknown'
db_host    = db_info[2] if db_info else 'unknown'
db_version = db_info[3] if db_info else 'unknown'
db_usage   = db_info[4] if db_info else 'unknown'

summary = f"""SAP BW-on-HANA Reporting Layer Overview
SID:{db_sid} DB:{db_name} Host:{db_host} Version:{db_version} Usage:{db_usage}
Calculation views in _SYS_BIC: {len(df_obj)}

By view type (CSV):
{by_type.reset_index().to_csv(index=False, lineterminator=chr(10)).strip()}

By BW category (CSV):
{by_category.reset_index().to_csv(index=False, lineterminator=chr(10)).strip()}

Disk usage (CSV):
{df_disk.to_csv(index=False, lineterminator=chr(10)).strip()}

Sample view names (first 15, CSV):
{df_obj['VIEW_NAME'].head(15).to_csv(index=False, lineterminator=chr(10)).strip()}
"""
print(summary)

# ── 4. Send to Ollama ─────────────────────────────────────────────────────────
prompt = f"""You are a SAP BW data architect reviewing an SAP BW-on-HANA system.

{summary}

Please:
1. Describe what this BW landscape looks like — scale, maturity, standard vs custom content
2. Identify which areas of the business are likely covered based on the view names
3. Suggest 2-3 useful queries or analyses that could be run against this data
"""

import json as _json, time as _time
print(f"Sending to Ollama ({MODEL}) ...")
t0 = _time.time()
r = requests.post(
    f'{OLLAMA_HOST}/api/generate',
    json={
        'model': MODEL,
        'prompt': prompt,
        'stream': True,
        'options': {
            'num_ctx': 4096,
            'num_predict': 512,
        },
    },
    stream=True,
    timeout=600,
)
r.raise_for_status()
print("\n── Ollama Analysis ──────────────────────────────────────")
for line in r.iter_lines():
    if not line:
        continue
    chunk = _json.loads(line)
    tok = chunk.get('response', '')
    if tok:
        print(tok, end="", flush=True)
    if chunk.get('done'):
        tps = chunk.get('eval_count', 0) / (chunk.get('eval_duration', 1) / 1e9)
        print(f"\n\n[tokens: prompt={chunk.get('prompt_eval_count')} "
              f"out={chunk.get('eval_count')} {tps:.1f} tok/s "
              f"total={_time.time()-t0:.1f}s]")
