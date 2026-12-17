import os
import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv(override=True)

SAP_HOST     = os.getenv('SAP_HOST')
SAP_SYSNR    = os.getenv('SAP_SYSNR')
SAP_CLIENT   = os.getenv('SAP_CLIENT')
SAP_USER     = os.getenv('SAP_USER')
SAP_PASSWORD = os.getenv('SAP_PASSWORD')
CONTROLLING_AREA = os.getenv('SAP_CONTROLLING_AREA', '1000')
OLLAMA_HOST  = os.getenv('OLLAMA_HOST', 'http://localhost:11434')
MODEL        = os.getenv('OLLAMA_MODEL', 'llama3.2:3b')

# ── 1. Connect to SAP ──────────────────────────────────────────────
import pyrfc
conn = pyrfc.Connection(
    ashost=SAP_HOST,
    sysnr=SAP_SYSNR,
    client=SAP_CLIENT,
    user=SAP_USER,
    passwd=SAP_PASSWORD
)
print("SAP connected.")

# ── 2. Pull cost centres from one controlling area ────────────────
result = conn.call('BAPI_COSTCENTER_GETLIST', CONTROLLINGAREA=CONTROLLING_AREA)
conn.close()

# ── 3. Aggregate with pandas ──────────────────────────────────────
df = pd.DataFrame(result['COSTCENTER_LIST'])
df = df[df['COCNTR_TXT'].str.strip() != ''][['COSTCENTER', 'COCNTR_TXT']].copy()
df.columns = ['cost_center', 'description']

# Derive country from trailing "(XX)" in name
df['country'] = df['description'].str.extract(r'\(([A-Z]{2})\)$')
df['dept'] = df['description'].str.replace(r'\s*\([A-Z]{2}\)$', '', regex=True).str.strip()

by_country = df.groupby('country')['cost_center'].count().sort_values(ascending=False)
by_dept    = df.groupby('dept')['cost_center'].count().sort_values(ascending=False)

# CSV format uses ~30 % fewer tokens than pandas to_string() (no alignment spaces)
summary = f"""Cost centre overview — Controlling Area {CONTROLLING_AREA}
Total: {len(df)}

By country (CSV):
{by_country.reset_index().to_csv(index=False, lineterminator=chr(10)).strip()}

Top departments (top 15, CSV):
{by_dept.head(15).reset_index().to_csv(index=False, lineterminator=chr(10)).strip()}

Sample cost centres (first 10, CSV):
{df.head(10).to_csv(index=False, lineterminator=chr(10)).strip()}
"""
print(summary)

# ── 4. Send to Ollama ─────────────────────────────────────────────
prompt = f"""You are a business analyst reviewing SAP organisational structure data.

{summary}

Please:
1. Describe what this company structure looks like (industry, scale, geography)
2. Highlight any interesting patterns in how cost centres are organised
3. Suggest 2-3 questions worth investigating with more detailed financial data
"""

print(f"Sending to Ollama ({MODEL}) ...")
import json as _json, time as _time
t0 = _time.time()
r = requests.post(
    f'{OLLAMA_HOST}/api/generate',
    json={
        'model': MODEL,
        'prompt': prompt,
        'stream': True,
        'options': {
            'num_ctx': 4096,    # prevents OOM — context window is 4 k tokens
            'num_predict': 512, # analysis summaries never need more than this
        },
    },
    stream=True,
    timeout=600,
)
r.raise_for_status()
print("\n── Ollama Analysis ──────────────────────────────────────")
full = ""
for line in r.iter_lines():
    if not line:
        continue
    chunk = _json.loads(line)
    tok = chunk.get('response', '')
    if tok:
        print(tok, end="", flush=True)
        full += tok
    if chunk.get('done'):
        tps = chunk.get('eval_count', 0) / (chunk.get('eval_duration', 1) / 1e9)
        print(f"\n\n[tokens: prompt={chunk.get('prompt_eval_count')} "
              f"out={chunk.get('eval_count')} {tps:.1f} tok/s "
              f"total={_time.time()-t0:.1f}s]")
