# ============================================================
#  CSME TOOLKIT BOT - ME TOOLS MODULE
#  Core logic extracted from CSMEGUI.PY
# ============================================================

import os
import re
import subprocess
import time
import shutil

DESCRIPTOR_SIG = b'\x5A\xA5\xF0\x0F'


def parse_flash_descriptor(data):
    """Parse Intel Flash Descriptor and return region boundaries."""
    if DESCRIPTOR_SIG not in data[:32]:
        return None, "Descriptor signature not found. Not a valid full BIOS image."

    try:
        frba = ((int.from_bytes(data[0x14:0x18], 'little') >> 12) & 0xFF0)

        # BIOS region (FLREG1)
        flreg1 = int.from_bytes(data[frba + 0x04:frba + 0x08], 'little')
        bios_base  = (flreg1 & 0x7FFF) << 12
        bios_limit = (((flreg1 >> 16) & 0x7FFF) << 12) | 0xFFF

        # ME region (FLREG2)
        flreg2 = int.from_bytes(data[frba + 0x08:frba + 0x0C], 'little')
        me_base  = (flreg2 & 0x7FFF) << 12
        me_limit = (((flreg2 >> 16) & 0x7FFF) << 12) | 0xFFF

        return {
            'bios_base':  bios_base,
            'bios_limit': bios_limit,
            'me_base':    me_base,
            'me_limit':   me_limit,
            'frba':       frba,
        }, None

    except Exception as e:
        return None, f"Descriptor parse error: {e}"


def extract_bios_region(input_path, output_path):
    """Extract BIOS region from a full firmware image."""
    try:
        with open(input_path, 'rb') as f:
            data = f.read()

        regions, err = parse_flash_descriptor(data)
        if err:
            return False, err

        bios_base  = regions['bios_base']
        bios_limit = regions['bios_limit']

        if bios_limit <= bios_base:
            return False, "Could not determine BIOS region boundaries."

        bios_data = data[bios_base:bios_limit + 1]
        size_kb = len(bios_data) // 1024

        with open(output_path, 'wb') as f:
            f.write(bios_data)

        return True, f"BIOS Region extracted successfully!\nSize: {size_kb} KB ({len(bios_data)} bytes)"

    except Exception as e:
        return False, f"Extraction failed: {e}"


def extract_me_region(input_path, output_path):
    """Extract ME region from a full firmware image."""
    try:
        with open(input_path, 'rb') as f:
            data = f.read()

        regions, err = parse_flash_descriptor(data)
        if err:
            return False, err

        me_base  = regions['me_base']
        me_limit = regions['me_limit']

        if me_limit <= me_base:
            return False, "Could not determine ME region boundaries."

        me_data = data[me_base:me_limit + 1]
        size_kb = len(me_data) // 1024

        with open(output_path, 'wb') as f:
            f.write(me_data)

        return True, f"ME Region extracted successfully!\nSize: {size_kb} KB ({len(me_data)} bytes)"

    except Exception as e:
        return False, f"Extraction failed: {e}"


def smart_join(file1_path, file2_path, output_path):
    """Join two BIOS chip files into one image. Auto-detects which has descriptor."""
    try:
        first_chip  = None
        second_chip = None

        for path in [file1_path, file2_path]:
            with open(path, 'rb') as f:
                header = f.read(32)
            if DESCRIPTOR_SIG in header:
                first_chip = path
            else:
                second_chip = path

        # Fallback: sort alphabetically
        if not first_chip or not second_chip:
            sorted_files  = sorted([file1_path, file2_path])
            first_chip  = sorted_files[0]
            second_chip = sorted_files[1]

        total_size = 0
        with open(output_path, 'wb') as out:
            for path in [first_chip, second_chip]:
                with open(path, 'rb') as f:
                    chunk = f.read()
                    out.write(chunk)
                    total_size += len(chunk)

        size_mb = total_size / (1024 * 1024)
        return True, f"Files joined successfully!\nTotal size: {size_mb:.2f} MB\nChip 1: {os.path.basename(first_chip)}\nChip 2: {os.path.basename(second_chip)}"

    except Exception as e:
        return False, f"Join failed: {e}"


def run_me_analyzer(mea_path, bios_path, temp_dir):
    """Run MEAnalyzer.exe and parse output. Windows only."""
    try:
        if not os.path.exists(mea_path):
            return None, f"MEAnalyzer not found at: {mea_path}"

        output_file = os.path.join(temp_dir, "mea_output.txt")

        # Run MEAnalyzer silently
        subprocess.run(
            f'"{mea_path}" "{bios_path}" -redir -skip -exit > "{output_file}"',
            shell=True,
            creationflags=0x08000000  # CREATE_NO_WINDOW
        )
        time.sleep(1.0)

        if not os.path.exists(output_file):
            return None, "MEAnalyzer produced no output."

        with open(output_file, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()

        return parse_mea_output(content), None

    except Exception as e:
        return None, f"Analysis error: {e}"


def parse_mea_output(content):
    """Parse MEAnalyzer output text into structured dict."""
    lines  = content.splitlines()
    result = {
        'version':   'N/A',
        'sku':       'N/A',
        'fit_ver':   'N/A',
        'size':      'N/A',
        'state':     'N/A',
        'raw':       content
    }

    for line in lines:
        clean = line.replace('║', '│').replace('═', '')
        parts = [x.strip() for x in clean.split('│') if x.strip()]
        if len(parts) >= 2:
            key = parts[0].replace(' ', '').lower()
            val = parts[1]
            if 'version' in key and result['version'] == 'N/A' and '.' in val:
                result['version'] = val
            elif 'sku' in key and result['sku'] == 'N/A':
                result['sku'] = val
            elif ('flashimagetool' in key or 'fitversion' in key) and result['fit_ver'] == 'N/A':
                result['fit_ver'] = val
            elif 'filesystemstate' in key and result['state'] == 'N/A':
                result['state'] = val
            elif 'size' in key and '0x' in val and result['size'] == 'N/A':
                try:
                    result['size'] = f"{int(val.split()[0], 16) / (1024 * 1024):.2f} MB"
                except:
                    result['size'] = val

    return result


def build_with_fit(fit_exe, bios_path, me_file, temp_dir, new_bios_region=None):
    """Run Intel FIT tool to rebuild clean firmware. Windows only."""
    try:
        if not os.path.exists(fit_exe):
            return False, None, f"FIT tool not found at: {fit_exe}"
        if not os.path.exists(bios_path):
            return False, None, "BIOS source file not found."
        if not os.path.exists(me_file):
            return False, None, "ME file not found."

        work_dir     = os.path.join(temp_dir, "fit_temp")
        if os.path.exists(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)
        os.makedirs(work_dir)

        out_bin_base = os.path.join(work_dir, "out.bin")
        cmd = [fit_exe, "-f", bios_path, "-me", me_file, "-o", out_bin_base, "-b"]
        if new_bios_region and os.path.exists(new_bios_region):
            cmd.extend(["-bios", new_bios_region])

        res = subprocess.run(cmd, capture_output=True, text=True,
                             creationflags=0x08000000)

        # Find output files
        output_files = [
            os.path.join(r, f)
            for r, _, fs in os.walk(work_dir)
            for f in fs
            if f.lower().endswith(".bin") and f.lower().startswith("out")
        ]

        if output_files:
            result_path = output_files[0]
            size_mb = os.path.getsize(result_path) / (1024 * 1024)
            return True, result_path, f"Firmware rebuilt successfully!\nOutput size: {size_mb:.2f} MB"
        else:
            err_msg = res.stderr if res.stderr else "FIT produced no output files."
            return False, None, f"Build failed:\n{err_msg}"

    except Exception as e:
        return False, None, f"Build error: {e}"


def find_me_files_in_repo(repo_path, version_hint=None):
    """List ME files in repo, optionally filtered by version string."""
    if not os.path.exists(repo_path):
        return []
    files = [f for f in os.listdir(repo_path)
             if f.lower().endswith(('.bin', '.rgn'))]
    if version_hint:
        files = [f for f in files if version_hint in f]
    return sorted(files)


def replace_bios_and_me_regions(source_path, new_bios_region_path, new_me_path, output_path):
    """
    Replace BIOS region AND ME region inside a full firmware image.

    source_path          - original full BIOS image (with flash descriptor)
    new_bios_region_path - replacement BIOS region file
    new_me_path          - replacement ME region file
    output_path          - where to save the rebuilt image

    Returns (success, message, details_dict)
    """
    try:
        # Read all input files
        with open(source_path, 'rb') as f:
            source_data = bytearray(f.read())

        with open(new_bios_region_path, 'rb') as f:
            new_bios_data = f.read()

        with open(new_me_path, 'rb') as f:
            new_me_data = f.read()

        # Parse flash descriptor to get region boundaries
        regions, err = parse_flash_descriptor(source_data)
        if err:
            return False, err, None

        bios_base  = regions['bios_base']
        bios_limit = regions['bios_limit']
        me_base    = regions['me_base']
        me_limit   = regions['me_limit']

        # Validate sizes
        bios_slot_size = bios_limit - bios_base + 1
        me_slot_size   = me_limit   - me_base   + 1

        if len(new_bios_data) > bios_slot_size:
            return False, (
                f"New BIOS region ({len(new_bios_data)//1024} KB) is larger than "
                f"BIOS slot in image ({bios_slot_size//1024} KB)."
            ), None

        if len(new_me_data) > me_slot_size:
            return False, (
                f"New ME region ({len(new_me_data)//1024} KB) is larger than "
                f"ME slot in image ({me_slot_size//1024} KB)."
            ), None

        # Replace BIOS region
        # Pad with 0xFF if smaller than slot (standard flash padding)
        bios_padded = new_bios_data + b'\xFF' * (bios_slot_size - len(new_bios_data))
        source_data[bios_base: bios_limit + 1] = bios_padded

        # Replace ME region
        me_padded = new_me_data + b'\xFF' * (me_slot_size - len(new_me_data))
        source_data[me_base: me_limit + 1] = me_padded

        # Write output
        with open(output_path, 'wb') as f:
            f.write(source_data)

        details = {
            'total_size_mb': len(source_data) / (1024 * 1024),
            'bios_base':     f"0x{bios_base:08X}",
            'bios_size_kb':  len(new_bios_data) // 1024,
            'me_base':       f"0x{me_base:08X}",
            'me_size_kb':    len(new_me_data) // 1024,
        }

        msg = (
            f"✅ BIOS + ME regions replaced successfully!\n\n"
            f"💾 BIOS region: {details['bios_size_kb']} KB → {details['bios_base']}\n"
            f"📦 ME region:   {details['me_size_kb']} KB → {details['me_base']}\n"
            f"📁 Output size: {details['total_size_mb']:.2f} MB"
        )
        return True, msg, details

    except Exception as e:
        return False, f"Replace failed: {e}", None


# ── SKU keyword maps ─────────────────────────────────────────
# Maps MEAnalyzer SKU text fragments → filename keyword tokens
# Add more mappings here as you discover new SKU naming patterns
SKU_KEYWORD_MAP = [
    # Corporate / Consumer
    ("corporate lp",   ["CON_LP", "COR_LP", "CORP_LP"]),
    ("corporate h",    ["CON_H",  "COR_H",  "CORP_H"]),
    ("corporate",      ["CON",    "COR",    "CORP"]),
    ("consumer lp",    ["CON_LP", "CSM_LP"]),
    ("consumer h",     ["CON_H",  "CSM_H"]),
    ("consumer",       ["CON",    "CSM"]),
    # LP / H suffix alone
    ("lp",             ["_LP"]),
    ("h",              ["_H"]),
]

def _sku_keywords(sku_str):
    """Return list of filename keyword tokens for a given SKU string."""
    if not sku_str or sku_str == 'N/A':
        return []
    s = sku_str.strip().lower()
    for pattern, tokens in SKU_KEYWORD_MAP:
        if pattern in s:
            return tokens
    return []


def _score_me_file(filename, version, sku_tokens, expected_size_bytes=None):
    """
    Score a ME filename for how well it matches version + SKU + size.
    Higher score = better match.
    Returns integer score.
    """
    fname = filename.upper()
    score = 0

    # Version match (exact full version beats partial)
    if version and version.upper() in fname:
        score += 100
    elif version:
        # partial: match first 3 parts e.g. 11.8.77
        parts = version.split('.')
        for n in range(len(parts), 0, -1):
            partial = '.'.join(parts[:n])
            if partial in fname:
                score += n * 10
                break

    # SKU match
    for token in sku_tokens:
        if token.upper() in fname:
            score += 50
            break

    # Size proximity (if we know expected size)
    if expected_size_bytes:
        try:
            import os as _os
            # Can't check size here (no path), scored later
            pass
        except:
            pass

    return score


def smart_find_me_file(repo_path, version, sku_str, fit_ver=None):
    """
    Find the best matching ME file in repo_path given:
      - version  : full ME version string e.g. '11.8.77.3664'
      - sku_str  : SKU string from MEAnalyzer e.g. 'Corporate LP'
      - fit_ver  : FIT version string e.g. '11.8.50.3425' (optional hint)

    Returns (best_filename, all_candidates_scored) or (None, [])
    """
    if not os.path.exists(repo_path):
        return None, []

    all_files   = [f for f in os.listdir(repo_path)
                   if f.lower().endswith(('.bin', '.rgn'))]
    sku_tokens  = _sku_keywords(sku_str)

    # Score every file
    scored = []
    for fname in all_files:
        score = _score_me_file(fname, version, sku_tokens)

        # Penalise opposite LP/H mismatch
        is_lp = '_LP' in fname.upper()
        is_h  = '_H_' in fname.upper() or fname.upper().endswith('_H') or '_H.' in fname.upper()
        want_lp = any('LP' in t.upper() for t in sku_tokens)
        want_h  = any(t.upper() in ('_H', 'CON_H', 'COR_H') for t in sku_tokens)

        if want_lp and is_h and not is_lp:
            score -= 80   # strong penalty: wanted LP, got H
        if want_h and is_lp:
            score -= 80   # strong penalty: wanted H, got LP

        # Bonus: file size (PRD / production files preferred)
        if 'PRD' in fname.upper():
            score += 5
        if 'EXTR' in fname.upper():
            score -= 5    # prefer non-EXTR files for rebuilding

        scored.append((score, fname))

    scored.sort(key=lambda x: x[0], reverse=True)

    if scored and scored[0][0] > 0:
        return scored[0][1], scored
    return None, scored


def smart_find_fit_tool(fit_repo_path, me_version, fit_ver_hint=None):
    """
    Find the best matching FIT tool for a given ME version.

    Strategy:
      1. Parse folder names to extract version numbers
      2. Must match ME major.minor version (e.g. ME 11.8 → FIT 11.x)
      3. Among matches, pick highest FIT version (most up to date)
      4. If fit_ver_hint given, prefer FIT >= hint version

    Returns (fit_exe_path, folder_name) or (None, None)
    """
    if not os.path.exists(fit_repo_path) or not me_version:
        return None, None

    me_parts = me_version.split('.')
    if len(me_parts) < 2:
        return None, None

    me_major = int(me_parts[0])
    me_minor = int(me_parts[1])

    candidates = []

    for folder in os.listdir(fit_repo_path):
        folder_path = os.path.join(fit_repo_path, folder)
        if not os.path.isdir(folder_path):
            continue

        # Find fit.exe inside this folder (may be nested)
        fit_exe = None
        for root, dirs, files in os.walk(folder_path):
            for f in files:
                if f.lower() == 'fit.exe':
                    fit_exe = os.path.join(root, f)
                    break
            if fit_exe:
                break

        if not fit_exe:
            continue

        # Extract version from folder name
        # Folder names like: FIT_14.0.30.1004 or CSME_SPS_11.8.50 or 11.8.50.3425
        import re
        ver_match = re.search(r'(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?', folder)
        if not ver_match:
            continue

        fit_major = int(ver_match.group(1))
        fit_minor = int(ver_match.group(2))
        fit_patch = int(ver_match.group(3))
        fit_build = int(ver_match.group(4)) if ver_match.group(4) else 0

        # Must match ME major version exactly
        if fit_major != me_major:
            continue

        # Minor version should match (FIT minor >= ME minor preferred)
        minor_diff = fit_minor - me_minor  # positive = FIT newer than ME

        candidates.append({
            'folder':     folder,
            'exe':        fit_exe,
            'fit_major':  fit_major,
            'fit_minor':  fit_minor,
            'fit_patch':  fit_patch,
            'fit_build':  fit_build,
            'minor_diff': minor_diff,
        })

    if not candidates:
        return None, None

    # Sort: prefer exact minor match first, then closest, then highest version
    def fit_sort_key(c):
        minor_match = 1 if c['minor_diff'] == 0 else 0
        # Penalise negative minor diff (FIT older than ME minor)
        minor_penalty = abs(c['minor_diff']) if c['minor_diff'] < 0 else 0
        return (
            minor_match,               # exact minor match first
            -minor_penalty,            # lower penalty better
            c['fit_minor'],            # higher minor better
            c['fit_patch'],            # higher patch better
            c['fit_build'],            # higher build better
        )

    candidates.sort(key=fit_sort_key, reverse=True)
    best = candidates[0]
    return best['exe'], best['folder']
