"""
Interactive HANA chat — type any question, get an AI answer backed by live HANA data.
Type 'quit' to exit. Type 'data' to see what was loaded. Type 'timing' to toggle timing.
"""

from dotenv import load_dotenv

load_dotenv(override=True)

import os
import time
import json
import pandas as pd
import requests
from hdbcli import dbapi

OLLAMA = os.getenv('OLLAMA_HOST', 'http://localhost:11434')
MODEL = os.getenv('OLLAMA_MODEL', 'llama3.2:3b')
SAP_CLIENT = os.getenv('SAP_CLIENT', '100')

show_timing = True  # toggle with 'timing' command


def t(label, start):
    elapsed = time.time() - start
    if show_timing:
        print(f"  [TIMING] {label}: {elapsed:.2f}s")
    return elapsed


# ── Connect and load HANA data ────────────────────────────────────────────────
t0_total = time.time()
print(f"Connecting to HANA ({os.getenv('HANA_HOST')}:{os.getenv('HANA_PORT')})...")

t0 = time.time()
conn = dbapi.connect(
    address=os.getenv('HANA_HOST'), port=int(os.getenv('HANA_PORT')),
    user=os.getenv('HANA_USER'), password=os.getenv('HANA_PASSWORD'),
    databaseName=os.getenv('HANA_DB'), encrypt=True, sslValidateCertificate=False
)
t("HANA TCP connect", t0)
cur = conn.cursor()

t0 = time.time()
cur.execute("SELECT SYSTEM_ID, DATABASE_NAME, HOST, VERSION FROM SYS.M_DATABASE")
r = cur.fetchone()
sys_id, db_name, db_host, db_ver = r
t("SYS.M_DATABASE query", t0)

t0 = time.time()
cur.execute("""
    SELECT USAGE_TYPE,
           ROUND(FILE_SIZE/1073741824.0,2) AS alloc_gb,
           ROUND(USED_SIZE /1073741824.0,2) AS used_gb
    FROM SYS.M_DISK_USAGE ORDER BY USED_SIZE DESC
""")
df_disk = pd.DataFrame(cur.fetchall(), columns=['Usage Type', 'Allocated GB', 'Used GB'])
t("SYS.M_DISK_USAGE query", t0)

t0 = time.time()
cur.execute("""
    SELECT VIEW_TYPE, COUNT(*) AS cnt
    FROM SYS.VIEWS WHERE SCHEMA_NAME='_SYS_BIC'
    GROUP BY VIEW_TYPE ORDER BY cnt DESC
""")
df_views = pd.DataFrame(cur.fetchall(), columns=['View Type', 'Count'])
t("SYS.VIEWS (_SYS_BIC) query", t0)

# NOTE: the view and column names below are made-up examples. Replace them with
# your own _SYS_BIC calc views. The pattern is what matters: load a project
# view, a user view and a transaction-type view into one context block.
t0 = time.time()
cur.execute('SELECT PROJECT_ID, PROJECT_NAME, CUSTOMER_NAME FROM "_SYS_BIC"."your.package/PROJECTS"')
df_proj = pd.DataFrame(cur.fetchall(), columns=['Project ID', 'Project Name', 'Customer'])
t("Projects view", t0)

t0 = time.time()
cur.execute(
    'SELECT USER_NAME, DESCRIPTION FROM "_SYS_BIC"."your.package/USERS" WHERE CLIENT = ?',
    (SAP_CLIENT,),
)
df_usr = pd.DataFrame(cur.fetchall(), columns=['Username', 'Description'])
df_usr['Type'] = df_usr['Description'].apply(
    lambda x: 'Technical' if any(w in str(x).lower()
                                 for w in
                                 ['transport', 'system', 'admin', 'rfc', 'service', 'batch', 'workflow']) else 'Human'
)
t("Users view", t0)

t0 = time.time()
cur.execute("""
    SELECT CODE, DESCRIPTION FROM "_SYS_BIC"."your.package/TRANSACTION_TYPES"
    WHERE CODE != '' ORDER BY DESCRIPTION
""")
df_bt = pd.DataFrame(cur.fetchall(), columns=['Code', 'Description'])
t("Transaction types view", t0)

t0 = time.time()
cur.execute('SELECT COUNT(*) FROM "_SYS_BIC"."your.package/LEDGER_ENTRIES"')
ledger_rows = cur.fetchone()[0]
t("Ledger entries COUNT(*)", t0)

conn.close()
t("Total HANA startup", t0_total)
print(f"Loaded. HANA {sys_id}/{db_name} on {db_host} ({db_ver})\n")

# ── Context block sent with every prompt ─────────────────────────────────────
# CSV format saves ~30% tokens vs to_string(); rows are capped to keep prompt
# well under the 4096-token window (prompt + answer must both fit).
HANA_CONTEXT = f"""=== SAP HANA LIVE DATA (read-only) ===
System: {sys_id}/{db_name} host={db_host} ver={db_ver}

Disk (CSV):
{df_disk.to_csv(index=False, lineterminator=chr(10)).strip()}

BW views in _SYS_BIC — total {int(df_views['Count'].sum())} (CSV):
{df_views.to_csv(index=False, lineterminator=chr(10)).strip()}

Projects — first 20 (CSV):
{df_proj.head(20).to_csv(index=False, lineterminator=chr(10)).strip()}

Users client {SAP_CLIENT} — total {len(df_usr)} human={len(df_usr[df_usr['Type'] == 'Human'])} technical={len(df_usr[df_usr['Type'] == 'Technical'])}
Technical: {', '.join(df_usr[df_usr['Type'] == 'Technical']['Username'].tolist())}

Transaction types — total {len(df_bt)}, first 15 (CSV):
{df_bt.head(15).to_csv(index=False, lineterminator=chr(10)).strip()}

Ledger entries: {ledger_rows:,}
=== END ==="""

context_tokens_approx = len(HANA_CONTEXT.split())
if show_timing:
    print(f"  [INFO] Context size: ~{context_tokens_approx} words (~{context_tokens_approx * 1.3:.0f} tokens)")

# ── Chat loop ─────────────────────────────────────────────────────────────────
print("=" * 60)
print("SAP HANA Chat — ask anything about this system.")
print("Commands: 'data' = show loaded data | 'timing' = toggle timing | 'quit' = exit")
print("=" * 60)

while True:
    try:
        question = input("\nYou: ").strip()
    except (KeyboardInterrupt, EOFError):
        print("\nGoodbye.")
        break

    if not question:
        continue
    if question.lower() == 'quit':
        print("Goodbye.")
        break
    if question.lower() == 'data':
        print(HANA_CONTEXT)
        continue
    if question.lower() == 'timing':
        show_timing = not show_timing
        print(f"Timing {'ON' if show_timing else 'OFF'}")
        continue

    prompt = f"""You are an SAP system analyst with access to live data pulled directly
from an SAP HANA system. Use the data below to answer the question.
Be specific and reference the actual numbers.

{HANA_CONTEXT}

Question: {question}

Answer:"""

    t0_llm = time.time()
    if show_timing:
        print(f"  [TIMING] Prompt size: ~{len(prompt.split())} words — sending to {MODEL} ...")

    print("\nOllama: ", end="", flush=True)
    first_token_time = None
    try:
        # Streaming: tokens print as they arrive instead of waiting for the full response
        r = requests.post(
            f'{OLLAMA}/api/generate',
            json={
                'model': MODEL,
                'prompt': prompt,
                'stream': True,
                'options': {
                    'num_ctx': 4096,  # small context keeps memory use low
                    'num_predict': 768,  # chat answers rarely need more; saves GPU time
                },
            },
            stream=True,
            timeout=300,
        )
        r.raise_for_status()

        full_response = ""
        for line in r.iter_lines():
            if not line:
                continue
            chunk = json.loads(line)
            token = chunk.get('response', '')
            if token:
                if first_token_time is None:
                    first_token_time = time.time()
                    if show_timing:
                        print(f"\n  [TIMING] Time to first token: {first_token_time - t0_llm:.2f}s")
                        print("Ollama: ", end="", flush=True)
                print(token, end="", flush=True)
                full_response += token
            if chunk.get('done'):
                break

        print()  # newline after response
        if show_timing:
            total_llm = time.time() - t0_llm
            chars = len(full_response)
            print(
                f"  [TIMING] Total LLM time: {total_llm:.2f}s | Response: {chars} chars | ~{chars / total_llm:.0f} chars/sec")

    except Exception as e:
        print(f"\nError: {e}")
