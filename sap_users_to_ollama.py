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
OLLAMA_HOST  = os.getenv('OLLAMA_HOST', 'http://localhost:11434')
MODEL        = os.getenv('OLLAMA_MODEL', 'llama3.2:3b')

# ── 1. Connect to SAP ──────────────────────────────────────────────
import pyrfc
conn = pyrfc.Connection(
    ashost=SAP_HOST, sysnr=SAP_SYSNR,
    client=SAP_CLIENT, user=SAP_USER, passwd=SAP_PASSWORD
)
print("SAP connected.")

# ── 2. Get user list ───────────────────────────────────────────────
r = conn.call('BAPI_USER_GETLIST', MAX_ROWS=500)
users = r.get('USERLIST', [])
print(f"Fetching details for {len(users)} users...")

rows = []
for u in users[:200]:  # cap at 200 to avoid long-running loops on large systems
    d = conn.call('BAPI_USER_GET_DETAIL', USERNAME=u['USERNAME'])
    addr  = d.get('ADDRESS', {})
    logon = d.get('LOGONDATA', {})
    rows.append({
        'username':   u['USERNAME'],
        'fullname':   addr.get('FULLNAME', '').strip(),
        'user_type':  logon.get('USTYP', ''),
        'valid_to':   logon.get('GLTGB', ''),
        'last_login_date': logon.get('LDATE', ''),  # date of last login, not time
    })

conn.close()

# ── 3. Aggregate with pandas ───────────────────────────────────────
df = pd.DataFrame(rows)

USER_TYPES = {'A': 'Dialog', 'B': 'System', 'C': 'Comm.', 'L': 'Reference', 'S': 'Service'}
df['type_label'] = df['user_type'].map(USER_TYPES).fillna('Unknown')

by_type   = df.groupby('type_label')['username'].count().sort_values(ascending=False)
never_used = df[df['last_login_date'].str.strip() == '']
active     = df[df['last_login_date'].str.strip() != ''].sort_values('last_login_date', ascending=False)

summary = f"""SAP User Overview — Client {SAP_CLIENT}
Total: {len(df)}  Never logged in: {len(never_used)}

By type (CSV):
{by_type.reset_index().to_csv(index=False, lineterminator=chr(10)).strip()}

Recently active, top 10 (CSV):
{active[['username','fullname','type_label','last_login_date']].head(10).to_csv(index=False, lineterminator=chr(10)).strip()}

Never-logged-in sample, first 10 (CSV):
{never_used[['username','fullname','type_label']].head(10).to_csv(index=False, lineterminator=chr(10)).strip()}
"""
print(summary)

# ── 4. Send to Ollama ──────────────────────────────────────────────
prompt = f"""You are an SAP security and user management analyst.

{summary}

Please:
1. Summarise the user landscape (scale, types, activity)
2. Flag any security concerns (e.g. unused accounts, suspicious patterns)
3. Suggest 2-3 actionable recommendations for user account hygiene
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
