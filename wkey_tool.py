# ============================================================
#  CSME TOOLKIT BOT - WINDOWS KEY TOOL MODULE
#  Core logic extracted from wkey.py
# ============================================================

import re
import shutil
import datetime

KEY_REGEX = re.compile(rb"[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}")


def find_key_and_block(data):
    """Find Windows product key and surrounding block in BIOS binary."""
    m = KEY_REGEX.search(data)
    if not m:
        return None, None, None, None

    key_offset  = m.start()
    key         = m.group(0).decode("ascii")
    block_start = max(0, key_offset - 32)
    block       = data[block_start: key_offset + len(key)]
    return key, key_offset, block_start, block


def scan_windows_key(bios_path):
    """
    Scan a BIOS file for Windows product key.
    Returns (success, message, key, key_offset, block_start)
    """
    try:
        with open(bios_path, 'rb') as f:
            data = f.read()

        key, key_off, block_start, block = find_key_and_block(data)

        if not key:
            return False, "❌ No Windows product key found in this BIOS.", None, None, None

        msg = (
            f"✅ Windows Key Found!\n\n"
            f"🔑 Key: `{key}`\n"
            f"📍 Key offset: 0x{key_off:X}\n"
            f"📦 Block from: 0x{block_start:X}\n"
            f"📏 Block size: {len(block)} bytes"
        )
        return True, msg, key, key_off, block_start

    except Exception as e:
        return False, f"Scan failed: {e}", None, None, None


def copy_windows_key(source_path, target_path, output_path):
    """
    Copy Windows key block from source BIOS to target BIOS.
    Returns (success, message)
    """
    try:
        # Read source
        with open(source_path, 'rb') as f:
            src_data = f.read()

        key, key_off, block_start, block = find_key_and_block(src_data)
        if not key:
            return False, "❌ No Windows key found in SOURCE BIOS."

        # Read target
        with open(target_path, 'rb') as f:
            tgt_data = bytearray(f.read())

        if block_start + len(block) > len(tgt_data):
            return False, "❌ Target BIOS is smaller than source block. Cannot inject safely."

        # Inject block
        tgt_data[block_start: block_start + len(block)] = block

        # Write output
        with open(output_path, 'wb') as f:
            f.write(tgt_data)

        msg = (
            f"✅ Windows Key injected successfully!\n\n"
            f"🔑 Key: `{key}`\n"
            f"📍 Key offset: 0x{key_off:X}\n"
            f"📦 Block from: 0x{block_start:X}\n"
            f"📏 Block size: {len(block)} bytes"
        )
        return True, msg

    except Exception as e:
        return False, f"Injection failed: {e}"
