import os
import requests
from dotenv import load_dotenv

load_dotenv()

OLLAMA_HOST = os.getenv('OLLAMA_HOST', 'http://localhost:11434')
MODEL = os.getenv('OLLAMA_MODEL', 'llama3.2:3b')

response = requests.post(
    f'{OLLAMA_HOST}/api/generate',
    json={
        'model': MODEL,
        'prompt': 'Summarize this in one sentence: Sales in Q1 were 1.2M EUR, top customer is ACME Corp.',
        'stream': False
    },
    timeout=60
)
print(response.json()['response'])
