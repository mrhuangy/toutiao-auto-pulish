import glob
import sys
import os

os.chdir(r'C:\Users\Huangyx\WorkBuddy\2026-07-30-09-27-56\toutiao-auto-publisher')

# Find the latest article JSON file
files = sorted(glob.glob('outputs/*.json'), reverse=True)
article_files = [f for f in files if os.path.basename(f).startswith('20') and 'topic' not in f.lower()]

if not article_files:
    print('No article files found!')
    sys.exit(1)

latest = article_files[0]
print(f'Publishing: {latest}')

from main import cmd_publish
success = cmd_publish(latest, headless=False)
print(f'Result: {"SUCCESS" if success else "FAILED"}')
