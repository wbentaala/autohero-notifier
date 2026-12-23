#!/usr/bin/env python3
"""Debug Gist persistence"""

import os
import json
import requests

GIST_ID = os.environ.get('GIST_ID')
GH_PAT = os.environ.get('GH_PAT')

print(f"GIST_ID: {GIST_ID}")
print(f"GH_PAT set: {bool(GH_PAT)}")

if not GIST_ID or not GH_PAT:
    print("Missing credentials")
    exit(1)

# Test read
headers = {'Authorization': f'token {GH_PAT}'}
url = f'https://api.github.com/gists/{GIST_ID}'

print("\n--- Testing Gist READ ---")
r = requests.get(url, headers={'Authorization': f'token {GH_PAT}'}, timeout=10)
print(f"GET status: {r.status_code}")
if r.status_code == 200:
    data = r.json()
    files = data.get('files', {})
    print(f"Files in gist: {list(files.keys())}")
    if 'seen_cars.json' in files:
        content = files['seen_cars.json']['content']
        print(f"Content preview: {content[:200]}")
        cars = json.loads(content)
        print(f"Entries in cache: {len(cars)}")
    else:
        print("No seen_cars.json in gist")

# Test write
print("\n--- Testing Gist WRITE ---")
test_content = json.dumps({"test": "test", "timestamp": "2024-01-01T00:00:00"})
payload = {'files': {'seen_cars.json': {'content': test_content}}}
headers = {'Authorization': f'token {GH_PAT}', 'Content-Type': 'application/json'}
r = requests.patch(f'https://api.github.com/gists/{GIST_ID}', headers={'Authorization': f'token {GH_PAT}', 'Content-Type': 'application/json'}, json=payload, timeout=10)
print(f"PATCH status: {r.status_code}")
if r.status_code != 200:
    print(f"Error: {r.text}")