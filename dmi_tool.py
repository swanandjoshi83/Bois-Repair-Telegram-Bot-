# ============================================================
#  CSME TOOLKIT BOT - HP DMI TOOL MODULE
#  Core logic extracted from hpdmi.py
# ============================================================

import re

# DMI block fields (relative offset, size, name)
DMI_FIELDS = [
    (0x0000, 0x0020, "Serial Number"),
    (0x0020, 0x0080, "Product Name"),
    (0x00A0, 0x0020, "Serial+UUID (combo)"),
    (0x00C0, 0x0010, "UUID / MAC (raw)"),
    (0x00D0, 0x0020, "Part Number"),
    (0x00F0, 0x0020, "SKU / Product ID"),
    (0x0110, 0x0200, "Feature Byte"),
    (0x0310, 0x0020, "Country / Locale Code"),
    (0x0330, 0x0020, "Product Family"),
    (0x03F0, 0x0020, "BIOS Version"),
    (0x0410, 0x0020, "BIOS Build Date"),
    (0x0630, 0x0010, "EC Version"),
]

DMI_BLOCK_LENGTH = 0x650


def find_serial_anchor(data):
    """Find HP serial number pattern to anchor the DMI block."""
    patterns = [
        rb'5CD[A-Z0-9]{7,9}',
        rb'CND[A-Z0-9]{7,9}',
        rb'CNU[A-Z0-9]{7,9}'
    ]
    for p in patterns:
        match = re.search(p, data)
        if match:
            # Align to 16-byte boundary
            return (match.start() // 0x10) * 0x10
    return None


def find_windows_key_block(data):
    """Find Windows product key and surrounding block in BIOS."""
    match = re.search(
        rb'[A-Z0-9]{5}-[A-Z0-9]{5}-[A-Z0-9]{5}-[A-Z0-9]{5}-[A-Z0-9]{5}',
        data
    )
    if match:
        key_addr    = match.start()
        block_start = max(0, key_addr - 32)
        full_block  = data[block_start: key_addr + 29]
        return block_start, full_block, match.group().decode('ascii')
    return None, None, None


def read_dmi_fields(data, serial_addr):
    """Read all DMI fields from the block starting at serial_addr."""
    fields = []
    for rel_off, size, name in DMI_FIELDS:
        addr  = serial_addr + rel_off
        chunk = data[addr: addr + size]
        val   = chunk.split(b'\x00')[0].decode('latin-1', errors='ignore').strip()
        fields.append({
            'name':     name,
            'address':  f"0x{addr:08X}",
            'rel_off':  f"+0x{rel_off:04X}",
            'value':    val
        })
    return fields


def patch_dmi(source_path, target_path, output_path):
    """
    Copy 0x650 DMI block + Windows key from source BIOS to target BIOS.
    Returns (success, message, dmi_fields)
    """
    try:
        with open(source_path, 'rb') as f:
            source_data = f.read()
        with open(target_path, 'rb') as f:
            target_bytes = bytearray(f.read())

        # Find source serial anchor
        src_serial_addr = find_serial_anchor(source_data)
        if src_serial_addr is None:
            return False, "Could not find HP Serial Number pattern in SOURCE BIOS.", None

        # Find target serial anchor
        tgt_serial_addr = find_serial_anchor(target_bytes)
        if tgt_serial_addr is None:
            return False, "Could not find HP Serial Number pattern in TARGET BIOS.", None

        # Read source DMI fields for report
        dmi_fields = read_dmi_fields(source_data, src_serial_addr)

        # Copy DMI block
        dmi_block = source_data[src_serial_addr: src_serial_addr + DMI_BLOCK_LENGTH]
        target_bytes[tgt_serial_addr: tgt_serial_addr + DMI_BLOCK_LENGTH] = dmi_block

        # Copy Windows key block if present
        src_win_addr, src_win_block, src_key = find_windows_key_block(source_data)
        tgt_win_addr, _, _                   = find_windows_key_block(target_bytes)

        key_msg = ""
        if src_win_block and tgt_win_addr is not None:
            target_bytes[tgt_win_addr: tgt_win_addr + len(src_win_block)] = src_win_block
            key_msg = f"\n🔑 Windows Key also migrated: {src_key}"

        with open(output_path, 'wb') as f:
            f.write(target_bytes)

        msg = (
            f"✅ DMI block migrated successfully!\n"
            f"📦 Block size: 0x{DMI_BLOCK_LENGTH:X} bytes"
            f"{key_msg}"
        )
        return True, msg, dmi_fields

    except Exception as e:
        return False, f"DMI patch failed: {e}", None


def scan_dmi(bios_path):
    """
    Scan a BIOS file and return DMI fields.
    Returns (success, message, dmi_fields, windows_key)
    """
    try:
        with open(bios_path, 'rb') as f:
            data = f.read()

        serial_addr = find_serial_anchor(data)
        if serial_addr is None:
            return False, "No HP Serial Number pattern found in this BIOS.", None, None

        dmi_fields  = read_dmi_fields(data, serial_addr)
        _, _, wkey  = find_windows_key_block(data)

        return True, "DMI fields extracted successfully.", dmi_fields, wkey

    except Exception as e:
        return False, f"Scan failed: {e}", None, None
