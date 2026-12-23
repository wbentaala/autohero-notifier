#!/usr/bin/env python3
"""Save seen_cars.json to GitHub Gist"""

import json
import os
import requests

def main():
    gist_id = os.environ.get('GIST_ID')
    token = os.environ.get('GITHUB_TOKEN')
    
    if not gist_id or not token:
        print("GIST_ID or GITHUB_TOKEN not set, skipping save")
        return
    
    if not os.path.exists('seen_cars.json'):
        print("seen_cars.json not found, nothing to save")
        return
    
    with open('seen_cars.json', 'r') as f:
        content = f.read()
    
    headers = {
        'Authorization': f'token {token}',
        'Accept': 'application/vnd.github.v3+json'
    }
    url = f'https://api.github.com/gists/{gist_id}'
    
    payload = {
        'files': {
            'seen_cars.json': {
                'content': content
            }
        }
    }
    
    try:
        response = requests.patch(url, headers={'Authorization': f'token {token}', 'Content-Type': 'application/json'}, json=payload, timeout=10)
        if response.status_code == 200:
            print("Successfully saved seen_cars.json to Gist")
        else:
            print(f"Failed to save Gist: {response.status_code} - {response.text}")
    except Exception as e:
        print(f"Error saving to Gist: {e}")

if __name__ == '__main__':
    import json
    main()