# ============================================================
#  CSME TOOLKIT BOT - ME REPOSITORY MODULE
#  Manages ME region file storage and retrieval
# ============================================================

import os
import json

INDEX_FILE = "me_index.json"


def load_index(index_path):
    """Load the ME file index from JSON."""
    if not os.path.exists(index_path):
        return {}
    try:
        with open(index_path, 'r') as f:
            return json.load(f)
    except:
        return {}


def save_index(index_path, data):
    """Save the ME file index to JSON."""
    try:
        with open(index_path, 'w') as f:
            json.dump(data, f, indent=2)
        return True
    except:
        return False


def store_me_file(index_path, repo_path, filename, file_id,
                  version=None, platform=None, sku=None,
                  fit_version=None, size=None, uploaded_by=None):
    """
    Store a ME file reference in the index with full metadata.
    file_id is the Telegram file_id for downloading.
    Fields:
      version      - ME version string  (e.g. 12.0.45.1865)
      platform     - Platform/SKU name  (e.g. CNP-H Corporate)
      sku          - ME SKU             (e.g. Corporate, Consumer)
      fit_version  - FIT tool version   (e.g. 14.0.30)
      size         - File size string   (e.g. 5.25 MB)
      uploaded_by  - Uploader name/ID
    """
    from datetime import datetime
    index = load_index(index_path)
    index[filename] = {
        'file_id':     file_id,
        'version':     version     or 'unknown',
        'platform':    platform    or 'unknown',
        'sku':         sku         or 'unknown',
        'fit_version': fit_version or 'unknown',
        'size':        size        or 'unknown',
        'filename':    filename,
        'uploaded_by': uploaded_by or 'unknown',
        'saved_on':    datetime.now().strftime('%Y-%m-%d %H:%M'),
    }
    save_index(index_path, index)
    return True


def search_me_file(index_path, query):
    """Search for ME files matching query string (version, SKU, platform, filename)."""
    if not query:
        return {}
    index   = load_index(index_path)
    query   = query.strip().lower()
    matches = {
        k: v for k, v in index.items()
        if query in k.lower()
        or query in v.get('version',     '').lower()
        or query in v.get('platform',    '').lower()
        or query in v.get('sku',         '').lower()
        or query in v.get('fit_version', '').lower()
    }
    return matches


def list_all_me_files(index_path):
    """Return all ME files in index."""
    return load_index(index_path)


def delete_me_file(index_path, filename):
    """Remove a ME file from index."""
    index = load_index(index_path)
    if filename in index:
        del index[filename]
        save_index(index_path, index)
        return True
    return False


def format_me_list(index):
    """Format ME file list for Telegram message."""
    if not index:
        return "📭 No ME files stored yet."

    msg = f"📁 *ME Region Database ({len(index)} files)*\n"
    msg += "─" * 35 + "\n"
    for i, (name, info) in enumerate(sorted(index.items()), 1):
        ver  = info.get('version',     'unknown')
        sku  = info.get('sku',         'unknown')
        plat = info.get('platform',    'unknown')
        fit  = info.get('fit_version', 'unknown')
        sz   = info.get('size',        'unknown')
        date = info.get('saved_on',    'unknown')
        msg += (
            f"\n{i}. 📄 `{name}`\n"
            f"   📦 Version: `{ver}`\n"
            f"   🏷️ SKU: `{sku}`\n"
            f"   🖥️ Platform: `{plat}`\n"
            f"   💾 Size: `{sz}`\n"
            f"   📅 Saved: {date}\n"
        )
    return msg
