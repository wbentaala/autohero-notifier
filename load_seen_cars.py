#!/usr/bin/env python3
"""Load seen_cars.json from GitHub Gist"""

import json
import os
import requests

def main():
    gist_id = os.environ.get('GIST_ID')
    token = os.environ.get('GITHUB_TOKEN')
    
    if not gist_id or not token:
        print("GIST_ID or GITHUB_TOKEN not set, starting with empty cache")
        with open('seen_cars.json', 'w') as f:
            json.dump({}, f)
        return
    
    headers = {'Authorization': f'token {token}'}
    url = f'https://api.github.com/gists/{gist_id}'
    
    try:
        response = requests.get(url, headers=headers, timeout=10)
        if response.status_code == 200:
            gist_data = response.json()
            files = gist_data.get('files', {})
            if 'seen_cars.json' in files:
                content = files['seen_cars.json']['content']
                with open('seen_cars.json', 'w') as f:
                    f.write(content)
                print(f"Loaded seen_cars.json from Gist ({len(json.loads(content))} entries)")
            else:
                print("No seen_cars.json in Gist, starting fresh")
                with open('seen_cars.json', 'w') as f:
                    json.dump({}, f)
        elif response.status_code == 404:
            print("Gist not found, starting fresh")
            with open('seen_cars.json', 'w') as f:
                json.dump({}, f)
        else:
            print(f"Failed to load Gist: {response.status_code}, starting fresh")
            with open('seen_cars.json', 'w') as f:
                json.dump({}, f)
    except Exception as e:
        print(f"Error loading from Gist: {e}, starting fresh")
        with open('seen_cars.json', 'w') as f:
            json.dump({}, f)

if __name__ == '__main__':
    import json
    main()