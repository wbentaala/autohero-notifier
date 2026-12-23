#!/usr/bin/env python3
"""Inject secrets into config.yaml - run via GitHub Actions"""

import yaml
import os

def main():
    with open('config.yaml', 'rb') as f:
        config = yaml.safe_load(f)

    if os.environ.get('TELEGRAM_BOT_TOKEN'):
        config['telegram']['bot_token'] = os.environ['TELEGRAM_BOT_TOKEN']
    if os.environ.get('TELEGRAM_CHAT_ID'):
        config['telegram']['chat_id'] = os.environ['TELEGRAM_CHAT_ID']
    
    max_pages = os.environ.get('MAX_PAGES')
    if max_pages:
        config['autohero']['max_pages'] = int(max_pages)
    
    with open('config.yaml', 'w') as f:
        yaml.dump(config, f, default_flow_style=False, sort_keys=False, allow_unicode=True)

if __name__ == '__main__':
    import yaml, os
    main()