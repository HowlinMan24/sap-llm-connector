import os
from dotenv import load_dotenv

load_dotenv(override=True)

try:
    import pyrfc
except ImportError:
    print("ERROR: pyrfc is not installed.")
    print("To install it, you first need the SAP NWRFC SDK:")
    print("  1. Download from SAP Support Portal (Note 2573790) — requires SAP S-user")
    print("  2. Extract and set: export SAPNWRFC_HOME=/path/to/nwrfcsdk")
    print("  3. Then run: pip install git+https://github.com/SAP/PyRFC.git")
    raise SystemExit(1)

conn = pyrfc.Connection(
    ashost=os.getenv('SAP_HOST'),
    sysnr=os.getenv('SAP_SYSNR'),
    client=os.getenv('SAP_CLIENT'),
    user=os.getenv('SAP_USER'),
    passwd=os.getenv('SAP_PASSWORD')
)
result = conn.call('RFC_PING')
print("SAP connection OK:", result)
conn.close()
