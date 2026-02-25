# ============================================================
#  CSME TOOLKIT BOT - MAIN BOT
#  All-in-one BIOS toolkit for Telegram
#  Features:
#    - ME Region Extract
#    - BIOS Region Extract
#    - Smart Join (dual chip)
#    - ME Analysis (via MEAnalyzer.exe)
#    - Silent Rebuild (via FIT.exe)
#    - HP DMI Copy
#    - Windows Key Extract/Inject
#    - ME File Repository (store & download)
#    - Replace BIOS + ME Region
#    - Instructions / Help
# ============================================================

import os
import re
import html
import sys
import shutil
import logging
import asyncio
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler,
    CallbackQueryHandler, ConversationHandler, filters,
    ContextTypes
)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import (
    BOT_TOKEN, ADMIN_CHAT_ID, MEA_PATH,
    ME_REPO_PATH, FIT_REPO_PATH, TEMP_PATH, BOT_VERSION
)
from modules.me_tools  import (
    extract_bios_region, extract_me_region,
    smart_join, run_me_analyzer, build_with_fit, find_me_files_in_repo
)
from modules.dmi_tool  import scan_dmi, patch_dmi
from modules.wkey_tool import scan_windows_key, copy_windows_key
from modules.me_repo   import (
    store_me_file, search_me_file, list_all_me_files,
    delete_me_file, format_me_list, INDEX_FILE
)

# ── HTML escape helper ───────────────────────────────────────
import html as _html_mod

def esc(text: str) -> str:
    """Escape a string for Telegram HTML parse mode.
    Converts &, <, > to their HTML entities so dynamic
    values (filenames, versions, usernames) never break messages.
    """
    return _html_mod.escape(str(text))

# ── Logging ─────────────────────────────────────────────────
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ── Paths ────────────────────────────────────────────────────
INDEX_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), INDEX_FILE)
os.makedirs(TEMP_PATH, exist_ok=True)

# ── File size limits ─────────────────────────────────────────
MAX_FILE_SIZE_MB  = 16        # safe processing limit
TELEGRAM_LIMIT_MB = 20        # hard Telegram bot limit (receive)

# ── Conversation states ──────────────────────────────────────
(
    STATE_IDLE,
    STATE_WAIT_SOURCE_EXTRACT,
    STATE_WAIT_JOIN_1,
    STATE_WAIT_JOIN_2,
    STATE_WAIT_ANALYZE,
    STATE_WAIT_BUILD_BIOS,
    STATE_WAIT_BUILD_ME,
    STATE_WAIT_DMI_SOURCE,
    STATE_WAIT_DMI_TARGET,
    STATE_WAIT_WKEY_SOURCE,
    STATE_WAIT_WKEY_TARGET,
    STATE_WAIT_ME_UPLOAD,
    STATE_WAIT_ME_SELECTION,
    STATE_WAIT_JOIN_ME_SELECTION,
    # NEW states
    STATE_WAIT_REPLACE_ORIGINAL,
    STATE_WAIT_REPLACE_BIOS_REGION,
    STATE_WAIT_REPLACE_ME_SELECTION,
    # Size check workflow states
    STATE_ASK_SIZE_CHECK,
    STATE_WAIT_LARGE_FILE_1,
    STATE_WAIT_LARGE_FILE_2,
) = range(20)


# ════════════════════════════════════════════════════════════
#  STATS  (persistent JSON file next to bot.py)
# ════════════════════════════════════════════════════════════

import json

STATS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot_stats.json")

def _load_stats() -> dict:
    """Load stats from disk; return defaults if missing/corrupt."""
    try:
        with open(STATS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"total_users": 0, "unique_users": [], "total_builds": 0}

def _save_stats(stats: dict):
    try:
        with open(STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2)
    except Exception as e:
        logger.warning(f"Could not save stats: {e}")

def stats_record_user(user_id: int):
    """Record a unique user visit."""
    s = _load_stats()
    uid = str(user_id)
    if uid not in s.get("unique_users", []):
        s.setdefault("unique_users", []).append(uid)
        s["total_users"] = len(s["unique_users"])
        _save_stats(s)

def stats_record_build() -> dict:
    """Increment build counter and return updated stats."""
    s = _load_stats()
    s["total_builds"] = s.get("total_builds", 0) + 1
    _save_stats(s)
    return s

def stats_get() -> dict:
    return _load_stats()

def build_milestone_msg(stats: dict) -> str:
    """
    Return a milestone celebration string to show after a successful build.
    Shows total builds + unique users. Adds emoji celebration on round numbers.
    """
    builds = stats.get("total_builds", 0)
    users  = stats.get("total_users", 0)

    milestones = {1: "🎉 First build ever!", 10: "🔟 10 builds!", 50: "🏅 50 builds!",
                  100: "💯 100 builds!", 250: "🎖️ 250 builds!", 500: "🏆 500 builds!",
                  1000: "🌟 1000 builds!"}
    banner = milestones.get(builds, "")
    if not banner and builds % 100 == 0 and builds > 0:
        banner = f"🎊 {builds} builds milestone!"

    lines = [f"📊 <b>Bot Stats</b>"]
    if banner:
        lines.append(f"<b>{banner}</b>")
    lines.append(f"🔨 Total builds: <b>{builds}</b>")
    lines.append(f"👥 Total users:  <b>{users}</b>")
    return "\n".join(lines)



# ════════════════════════════════════════════════════════════
#  HELPERS
# ════════════════════════════════════════════════════════════

def is_admin(user_id):
    return user_id == ADMIN_CHAT_ID


def temp_path(filename):
    return os.path.join(TEMP_PATH, filename)


def cleanup_user_temp(user_id):
    """Delete ALL temp files and sub-folders for this user."""
    prefix = f"u{user_id}_"
    for item in os.listdir(TEMP_PATH):
        item_path = os.path.join(TEMP_PATH, item)
        if item.startswith(prefix):
            try:
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path)
                else:
                    os.remove(item_path)
            except Exception as e:
                logger.warning(f"Could not delete temp item {item}: {e}")


async def ask_file_size(update: Update, context: ContextTypes.DEFAULT_TYPE, operation: str, file_type: str = "BIOS"):
    """
    Ask user if their file is larger than 16MB and guide them accordingly.
    
    Args:
        operation: The operation being performed (e.g., 'extract_me', 'build', 'dmi')
        file_type: Type of file (e.g., 'BIOS', 'SOURCE BIOS', 'TARGET BIOS')
    """
    context.user_data['pending_operation'] = operation
    context.user_data['pending_file_type'] = file_type
    
    keyboard = [
        [InlineKeyboardButton("✅ No, under 16 MB", callback_data=f"size_under_{operation}")],
        [InlineKeyboardButton("⚠️ Yes, over 16 MB", callback_data=f"size_over_{operation}")],
    ]
    
    await update.message.reply_text(
        f"📏 <b>File Size Check</b>\n\n"
        f"Is your {file_type} file <b>larger than 16 MB</b>?\n\n"
        f"💡 If YES, you'll need to split it into two parts\n"
        f"   and send them separately (we'll join them first).\n\n"
        f"❓ Choose your file size:",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    return STATE_ASK_SIZE_CHECK


async def check_file_size(update: Update, doc) -> bool:
    """
    Returns True if file is within the safe processing limit.
    Sends a helpful message and returns False if it is too large.
    """
    size_mb = doc.file_size / (1024 * 1024)

    if size_mb > TELEGRAM_LIMIT_MB:
        await update.message.reply_text(
            f"🚫 <b>File Too Large</b>\n\n"
            f"Your file is <b>{size_mb:.1f} MB</b>, which exceeds Telegram's "
            f"bot receive limit of <b>{TELEGRAM_LIMIT_MB} MB</b>.\n\n"
            f"💡 <b>What to do:</b>\n"
            f"Split your BIOS into two halves and use the\n"
            f"🔗 <b>Join Dual Chip</b> function to re-combine them first.\n\n"
            f"Send /start to return to the menu.",
            parse_mode='HTML'
        )
        return False

    if size_mb > MAX_FILE_SIZE_MB:
        await update.message.reply_text(
            f"⚠️ <b>File Size Warning</b>\n\n"
            f"Your file is <b>{size_mb:.1f} MB</b>. The bot processes files "
            f"safely up to <b>{MAX_FILE_SIZE_MB} MB</b>.\n\n"
            f"💡 <b>Tip:</b> For large dual-chip BIOSes, consider splitting and "
            f"using the 🔗 <b>Join Dual Chip</b> function for best results.\n\n"
            f"Proceeding anyway — this may fail on very large files.",
            parse_mode='HTML'
        )
        # We warn but still allow — return True so processing continues

    return True


async def download_file(update, context, suffix=""):
    """Download the attached document and return local path."""
    doc = update.message.document
    if not doc:
        return None, "No file attached."

    # Size check
    ok = await check_file_size(update, doc)
    if not ok:
        return None, "File too large."

    user_id  = update.effective_user.id
    ext      = os.path.splitext(doc.file_name)[1].lower() or ".bin"
    filename = f"u{user_id}_{suffix}{ext}"
    path     = temp_path(filename)

    tg_file = await context.bot.get_file(doc.file_id)
    await tg_file.download_to_drive(path)
    return path, doc.file_name


async def send_file_to_user(update, context, file_path, caption=""):
    """Send a binary file back to the user."""
    with open(file_path, 'rb') as f:
        await update.message.reply_document(
            document=f,
            filename=os.path.basename(file_path),
            caption=caption
        )


def parse_me_sku(sku_string: str) -> dict:
    """
    Parse a MEAnalyzer SKU string into structured components.
    Real MEAnalyzer output examples:
      "Corporate H"  → family=CORP, platform=H
      "Corporate LP" → family=CORP, platform=LP
      "Consumer H"   → family=CON,  platform=H
      "Consumer LP"  → family=CON,  platform=LP
    Returns dict with keys: family, platform, raw
    """
    s = (sku_string or "").strip().upper()
    result = {"raw": sku_string, "family": None, "platform": None}

    if "CORP" in s:
        result["family"] = "CORP"
    elif "CON" in s:
        result["family"] = "CON"
    elif "SLIM" in s:
        result["family"] = "SLIM"

    # LP = Low Power (mobile/laptop), H = High-End (desktop/workstation)
    if " LP" in s or "_LP" in s or s.endswith("LP"):
        result["platform"] = "LP"
    elif " H" in s or "_H" in s or s.endswith(" H"):
        result["platform"] = "H"

    return result


def score_me_file(fname: str, version: str, sku_info: dict) -> int:
    """
    Score a repo ME filename against the detected version + SKU.
    Higher = better match. Below -10 = wrong type, excluded.

    +50  exact full version match   (14.0.47.1500 in fname)
    +30  major.minor.patch match    (14.0.47 in fname)
    +15  major.minor match          (14.0 in fname)
    +20  correct SKU family (CORP/CON)
    +15  correct platform (H / LP)
    -50  wrong SKU family            → hard exclude
    -40  wrong platform              → strong penalty
    """
    fname_up = fname.upper()
    score = 0

    # ── Version scoring ──────────────────────────────────────
    if version and version != 'N/A':
        parts = version.split(".")
        full  = version
        three = ".".join(parts[:3]) if len(parts) >= 3 else None
        two   = ".".join(parts[:2]) if len(parts) >= 2 else None

        if full in fname:
            score += 50
        elif three and three in fname:
            score += 30
        elif two and two in fname:
            score += 15

    # ── SKU family scoring ───────────────────────────────────
    family   = sku_info.get("family")
    platform = sku_info.get("platform")

    fname_has_corp = "CORP" in fname_up
    # CON must not accidentally match CORP
    fname_has_con  = bool(re.search(r'(^|[_\-])CON([_\-.]|$)', fname_up))

    if family == "CORP":
        if fname_has_corp:
            score += 20
        elif fname_has_con:
            score -= 50
    elif family == "CON":
        if fname_has_con:
            score += 20
        elif fname_has_corp:
            score -= 50

    # ── Platform scoring (H vs LP) ───────────────────────────
    fname_has_lp = bool(re.search(r'(^|[_\-])LP([_\-.]|$)', fname_up))
    fname_has_h  = bool(re.search(r'(^|[_\-])H([_\-.]|$)',  fname_up))

    if platform == "LP":
        if fname_has_lp:
            score += 15
        elif fname_has_h:
            score -= 40
    elif platform == "H":
        if fname_has_h:
            score += 15
        elif fname_has_lp:
            score -= 40

    return score


def filter_me_files_by_version_sku(me_files: list, version: str, sku: str, limit: int = 5) -> list:
    """
    Return up to `limit` ME files from the repo that best match
    the detected ME version + SKU (family + platform).
    Files with wrong family are excluded. Falls back to version-only if nothing passes.
    """
    if not me_files:
        return []

    sku_info = parse_me_sku(sku)

    scored = sorted(
        me_files,
        key=lambda f: score_me_file(f, version, sku_info),
        reverse=True
    )

    # Exclude clearly wrong-family files (score < -10)
    filtered = [f for f in scored if score_me_file(f, version, sku_info) > -10]

    if filtered:
        return filtered[:limit]

    # Fallback: version-only, no SKU filter
    fallback_info = {"family": None, "platform": None}
    version_only = sorted(
        me_files,
        key=lambda f: score_me_file(f, version, fallback_info),
        reverse=True
    )
    return version_only[:limit]


def _extract_version_str(text: str) -> str | None:
    """
    Extract the first dotted-number version string from any text.
    e.g. 'FIT 14.0.47.1500' → '14.0.47.1500'
         '14.0.47.1500 (Patched)' → '14.0.47.1500'
    Returns None if nothing found.
    """
    m = re.search(r'(\d+\.\d+(?:\.\d+){0,2})', str(text or ""))
    return m.group(1) if m else None


def find_fit_exe_for_version(fit_repo_path: str, fit_version: str) -> tuple:
    """
    Find the appropriate FIT.exe tool based on FIT VERSION from ME Analyzer.
    
    IMPORTANT: This function expects the FIT VERSION (e.g., 14.0.47.1500) 
    from ME Analyzer's 'fit_ver' field, NOT the ME region version.
    
    Direct port of the desktop app's auto_find_fit() logic using packaging.version.

    Desktop logic (csmeextract.py):
      1. Parse target version with packaging.version.parse()
      2. Walk FIT repo top-level dirs, extract first dotted number from folder name
      3. Only consider folders where: major == target.major AND folder_ver >= target_ver
      4. Assign priority=2 if exact match, priority=1 if minor matches, else priority=0
      5. Sort by (-priority, version) → exact first, same-minor second, then lowest version wins
      6. Walk chosen folder for fit.exe

    Returns: (fit_exe_path, folder_name, match_reason)
             fit_exe_path is None if nothing found.
    """
    try:
        from packaging import version as pkg_version
    except ImportError:
        # packaging not installed — install it silently then retry
        import subprocess as _sp
        _sp.check_call(
            [sys.executable, "-m", "pip", "install", "packaging", "-q"],
            stdout=_sp.DEVNULL, stderr=_sp.DEVNULL
        )
        from packaging import version as pkg_version

    if not os.path.exists(fit_repo_path):
        return None, None, "FIT repo not found"

    # ── Parse target version (FIT version from ME Analyzer) ─────
    target_ver_str = _extract_version_str(fit_version)
    if not target_ver_str:
        # No parseable version — return first fit.exe found
        for root, dirs, files in os.walk(fit_repo_path):
            if 'fit.exe' in [f.lower() for f in files]:
                fit_path = os.path.join(root, next(f for f in files if f.lower() == 'fit.exe'))
                return fit_path, os.path.basename(root), "fallback — no FIT version detected"
        return None, None, "No fit.exe found"

    try:
        target_v = pkg_version.parse(target_ver_str)
    except Exception:
        return None, None, f"Could not parse FIT version: {fit_version}"

    # ── Scan top-level dirs in FIT repo (same as desktop os.listdir) ──
    try:
        top_dirs = [d for d in os.listdir(fit_repo_path)
                    if os.path.isdir(os.path.join(fit_repo_path, d))]
    except Exception:
        return None, None, "Cannot read FIT repo directory"

    candidates = []   # list of (pkg_version_obj, folder_name, priority)

    for folder in top_dirs:
        # Extract first dotted-number token from folder name
        # Desktop: parts = [p for p in folder.split() if "." in p and p[0].isdigit()]
        parts = [p for p in folder.split() if "." in p and p[0].isdigit()]
        if not parts:
            continue
        try:
            f_v = pkg_version.parse(parts[0])
        except Exception:
            continue

        # Desktop condition: same major AND folder_ver >= target_ver
        if f_v.major != target_v.major:
            continue
        if f_v < target_v:
            continue

        # Priority: 2 = exact match (highest priority), 1 = same minor (preferred), 0 = different minor
        if f_v == target_v:
            priority = 2  # Exact match gets highest priority
        elif f_v.minor == target_v.minor:
            priority = 1  # Same minor gets medium priority
        else:
            priority = 0  # Different minor gets lowest priority
        candidates.append((f_v, folder, priority))

    if not candidates:
        # Fallback: nothing >= target with same major.
        # Prefer: same minor nearest lower, else any minor nearest lower
        lower_same_minor = []
        lower_any = []
        for folder in top_dirs:
            parts = [p for p in folder.split() if "." in p and p[0].isdigit()]
            if not parts:
                continue
            try:
                f_v = pkg_version.parse(parts[0])
            except Exception:
                continue
            if f_v.major != target_v.major:
                continue
            if f_v >= target_v:
                continue   # already handled above (no candidates)
            if f_v.minor == target_v.minor:
                lower_same_minor.append((f_v, folder))
            lower_any.append((f_v, folder))

        chosen_lower = None
        label = "nearest lower"
        if lower_same_minor:
            lower_same_minor.sort(key=lambda x: x[0], reverse=True)
            chosen_lower = lower_same_minor[0]
            label = "same minor, nearest lower"
        elif lower_any:
            lower_any.sort(key=lambda x: x[0], reverse=True)
            chosen_lower = lower_any[0]

        if chosen_lower:
            chosen_ver, chosen_folder = chosen_lower
            folder_path = os.path.join(fit_repo_path, chosen_folder)
            for root, _, files in os.walk(folder_path):
                if 'fit.exe' in [f.lower() for f in files]:
                    fit_path = os.path.join(root, next(f for f in files if f.lower() == 'fit.exe'))
                    return fit_path, chosen_folder, f"{label} → {chosen_folder}"

        return None, None, f"No FIT tool found for major version {target_v.major}"

    # ── Sort exactly as desktop: (-priority, version) ────────
    # Same minor first, then lowest version (closest match >= target)
    candidates.sort(key=lambda x: (-x[2], x[0]))

    chosen_ver, chosen_folder, priority = candidates[0]
    folder_path = os.path.join(fit_repo_path, chosen_folder)

    # Walk chosen folder for fit.exe (desktop uses os.walk too)
    for root, _, files in os.walk(folder_path):
        lower_files = [f.lower() for f in files]
        if 'fit.exe' in lower_files:
            fit_path = os.path.join(root, next(f for f in files if f.lower() == 'fit.exe'))
            if priority == 2:
                match_type = "exact match"
            elif priority == 1:
                match_type = "same minor ≥ target"
            else:
                match_type = "same major ≥ target"
            reason = f"{match_type} → {chosen_folder}"
            return fit_path, chosen_folder, reason

    return None, None, f"fit.exe not found inside {chosen_folder}"


def main_menu_keyboard():
    keyboard = [
        [
            InlineKeyboardButton("🔍 Analyze ME",        callback_data="cmd_analyze"),
            InlineKeyboardButton("📦 Extract ME Region",         callback_data="cmd_extract_me"),
        ],
        [
            InlineKeyboardButton("💾 Extract BIOS Region",       callback_data="cmd_extract_bios"),
            InlineKeyboardButton("🔗 Join Dual Chip",     callback_data="cmd_join"),
        ],
        [
            InlineKeyboardButton("🔨 Build Clean BIOS",   callback_data="cmd_build"),
            InlineKeyboardButton("🔄 Replace BIOS Region +ME",    callback_data="cmd_replace"),
        ],
        [
            InlineKeyboardButton("📋 HP DMI Copy",        callback_data="cmd_dmi"),
            InlineKeyboardButton("🔑 Windows Key",        callback_data="cmd_wkey"),
        ],
        [
            InlineKeyboardButton("📁 ME Repository",      callback_data="cmd_repo"),
            InlineKeyboardButton("📖 Instructions",       callback_data="cmd_instructions"),
        ],
        [
            InlineKeyboardButton("❓ Help",                callback_data="cmd_help"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


# ════════════════════════════════════════════════════════════
#  INSTRUCTIONS
# ════════════════════════════════════════════════════════════

INSTRUCTIONS_TEXT = (
    "📖 CSME TOOLKIT BOT — INSTRUCTIONS\n"
    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"

    "⚠️ FILE SIZE LIMITS\n"
    "• Bot processes files up to 16 MB safely.\n"
    "• Telegram's hard limit for bots is 20 MB.\n"
    "• Files above 20 MB cannot be received at all.\n"
    "• If your BIOS is larger, split it into two halves\n"
    "  and use the Join Dual Chip function.\n\n"

    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    "🔍 ANALYZE ME\n"
    "Send a full BIOS image. The bot extracts and reports\n"
    "ME version, SKU, FIT version, and state.\n\n"

    "📦 EXTRACT ME REGION\n"
    "Send a full BIOS image. Returns the ME region as a\n"
    "separate .bin file.\n\n"

    "💾 EXTRACT BIOS REGION\n"
    "Send a full BIOS image. Returns only the BIOS region.\n\n"

    "🔗 JOIN DUAL CHIP\n"
    "For dual-chip boards where the BIOS spans two chips:\n"
    "  1. Send chip 1 file\n"
    "  2. Send chip 2 file\n"
    "The bot auto-detects which chip goes first by scanning\n"
    "flash descriptors, joins them correctly, runs ME\n"
    "Analysis, then lets you pick a clean ME from the repo.\n\n"

    "🔨 BUILD CLEAN BIOS\n"
    "  1. Send your source BIOS image.\n"
    "  2. Select a ME file from the filtered list.\n"
    "  3. Bot uses Intel FIT to rebuild a clean BIOS.\n\n"

    "🔄 REPLACE BIOS + ME REGION\n"
    "Replace both BIOS and ME regions in one pass:\n"
    "  1. Send your original full BIOS image.\n"
    "  2. Send the new BIOS region file.\n"
    "  3. Select ME region from repo or send directly.\n"
    "  4. Bot builds and delivers the final image.\n\n"

    "📋 HP DMI COPY\n"
    "Copies Serial Number, UUID, Product Name, SKU and\n"
    "all DMI fields from one HP BIOS to another.\n"
    "  1. Send SOURCE BIOS (old/backup)\n"
    "  2. Send TARGET BIOS (new build)\n\n"

    "🔑 WINDOWS KEY\n"
    "Scan a BIOS for an embedded Windows OEM key,\n"
    "or inject a key from one BIOS into another.\n\n"

    "📁 ME REPOSITORY\n"
    "Browse and download stored ME firmware files.\n"
    "Admin can upload/delete ME files.\n\n"

    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    "💡 TIPS\n"
    "• Use /cancel at any time to abort cleanly.\n"
    "• ME file list is filtered by version + SKU\n"
    "  (Consumer vs Corporate) automatically — max 5 shown.\n"
    "• FIT tool is auto-selected based on detected ME version.\n"
    "• All temp files are deleted after each operation.\n"
)


async def cmd_instructions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(INSTRUCTIONS_TEXT)
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  COMMAND HANDLERS
# ════════════════════════════════════════════════════════════

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    user = update.effective_user
    stats_record_user(user.id)
    msg = (
        f"👋 Welcome, {esc(user.first_name)}!\n\n"
        f"⚙️ <b>CSME TOOLKIT BOT {esc(BOT_VERSION)}</b>\n"
        f"All-in-one Intel ME & BIOS utility\n\n"
        f"📎 Max file size: <b>16 MB</b> (Telegram limit: 20 MB)\n"
        f"For larger files, use 🔗 <b>Join Dual Chip</b>.\n\n"
        f"Select an operation below:"
    )
    await update.message.reply_text(
        msg,
        parse_mode='HTML',
        reply_markup=main_menu_keyboard()
    )
    return STATE_IDLE


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = (
        "📖 <b>CSME TOOLKIT BOT - HELP</b>\n\n"
        "<b>Commands:</b>\n"
        "/start — Main menu\n"
        "/instructions — Full usage guide\n"
        "/analyze — Analyze ME firmware\n"
        "/extract_me — Extract ME region\n"
        "/extract_bios — Extract BIOS region\n"
        "/join — Join two chip files\n"
        "/build — Build clean BIOS with FIT\n"
        "/replace — Replace BIOS + ME region\n"
        "/dmi — HP DMI copy utility\n"
        "/wkey — Windows Key utility\n"
        "/repo — ME file repository\n"
        "/listme — List stored ME files\n"
        "/getme <name> — Download ME file\n"
        "/cancel — Cancel current operation\n\n"
        "<b>Admin Commands:</b>\n"
        "/uploadme — Store ME file in repo\n"
        "/deleteme <name> — Remove ME file\n\n"
        "💡 <b>Tip:</b> Just send /start and use the menu buttons!\n"
        "📖 <b>Tip:</b> Send /instructions for full usage guide."
    )
    await update.message.reply_text(msg, parse_mode='HTML')
    return STATE_IDLE


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cleanup_user_temp(update.effective_user.id)
    context.user_data.clear()
    await update.message.reply_text(
        "❌ Operation cancelled.\n\nUse /start to return to menu.",
    )
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  CALLBACK QUERY (Menu Button) HANDLER
# ════════════════════════════════════════════════════════════

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data  = query.data

    actions = {
        "cmd_analyze":       cmd_analyze,
        "cmd_extract_me":    cmd_extract_me,
        "cmd_extract_bios":  cmd_extract_bios,
        "cmd_join":          cmd_join,
        "cmd_build":         cmd_build,
        "cmd_replace":       cmd_replace,
        "cmd_dmi":           cmd_dmi,
        "cmd_wkey":          cmd_wkey,
        "cmd_repo":          cmd_repo,
        "cmd_help":          help_cmd,
        "cmd_instructions":  cmd_instructions,
    }

    if data in actions:
        await query.edit_message_reply_markup(reply_markup=None)
        fake_update = Update(update.update_id, message=query.message)
        return await actions[data](fake_update, context)
    
    # Handle size check responses
    if data.startswith("size_under_"):
        operation = data.replace("size_under_", "")
        await query.edit_message_reply_markup(reply_markup=None)
        return await handle_size_under(query, context, operation)
    
    if data.startswith("size_over_"):
        operation = data.replace("size_over_", "")
        await query.edit_message_reply_markup(reply_markup=None)
        return await handle_size_over(query, context, operation)

    # Sub-menu callbacks for wkey
    if data == "wkey_scan":
        await query.edit_message_reply_markup(reply_markup=None)
        fake_update = Update(update.update_id, message=query.message)
        return await cmd_wkey_scan(fake_update, context)

    if data in ("wkey_inject", "wkey_inject_now"):
        await query.edit_message_reply_markup(reply_markup=None)
        fake_update = Update(update.update_id, message=query.message)
        context.user_data['wkey_action'] = 'inject'
        await fake_update.message.reply_text(
            "💉 <b>Inject Windows Key</b>\n\n"
            "📎 Send the TARGET BIOS file to inject the key into.\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_WKEY_TARGET

    return STATE_IDLE


async def handle_size_under(query, context: ContextTypes.DEFAULT_TYPE, operation: str):
    """Handle when user says file is under 16MB - proceed normally"""
    file_type = context.user_data.get('pending_file_type', 'BIOS')
    
    await query.message.reply_text(
        f"✅ Great! Your file is under 16 MB.\n\n"
        f"📎 Please send your {file_type} file (.bin)\n\n"
        f"Send /cancel to abort.",
        parse_mode='HTML'
    )
    
    # Route to appropriate state based on operation
    state_mapping = {
        'analyze': STATE_WAIT_ANALYZE,
        'extract_me': STATE_WAIT_SOURCE_EXTRACT,
        'extract_bios': STATE_WAIT_SOURCE_EXTRACT,
        'build': STATE_WAIT_BUILD_BIOS,
        'replace': STATE_WAIT_REPLACE_ORIGINAL,
        'dmi_source': STATE_WAIT_DMI_SOURCE,
        'dmi_target': STATE_WAIT_DMI_TARGET,
    }
    
    return state_mapping.get(operation, STATE_IDLE)


async def handle_size_over(query, context: ContextTypes.DEFAULT_TYPE, operation: str):
    """Handle when user says file is over 16MB - ask for split files"""
    file_type = context.user_data.get('pending_file_type', 'BIOS')
    context.user_data['large_file_operation'] = operation
    context.user_data['large_file_type'] = file_type
    
    await query.message.reply_text(
        f"📂 <b>Large File Detected</b>\n\n"
        f"Your {file_type} is over 16 MB, so we'll join two parts first.\n\n"
        f"Please split your file into two halves and send them:\n\n"
        f"📎 Send <b>FIRST HALF</b> of your {file_type} (.bin)\n\n"
        f"💡 The bot will auto-detect the correct order.\n\n"
        f"Send /cancel to abort.",
        parse_mode='HTML'
    )
    
    return STATE_WAIT_LARGE_FILE_1


async def handle_large_file_1(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle first half of large file"""
    path, orig_name = await download_file(update, context, "large_chip1")
    if not path:
        return STATE_IDLE
    
    context.user_data['large_file_1'] = path
    file_type = context.user_data.get('large_file_type', 'BIOS')
    
    await update.message.reply_text(
        f"✅ First half received: <code>{esc(orig_name)}</code>\n\n"
        f"📎 Now send <b>SECOND HALF</b> of your {file_type} (.bin)",
        parse_mode='HTML'
    )
    return STATE_WAIT_LARGE_FILE_2


async def handle_large_file_2(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle second half of large file and join them"""
    user_id = update.effective_user.id
    path, _ = await download_file(update, context, "large_chip2")
    if not path:
        return STATE_IDLE
    
    await update.message.reply_text("⏳ <b>Joining file halves...</b>", parse_mode='HTML')
    
    file1 = context.user_data.get('large_file_1')
    joined_path = temp_path(f"u{user_id}_large_joined.bin")
    
    ok, join_msg = smart_join(file1, path, joined_path)
    if not ok:
        await update.message.reply_text(f"❌ Join failed: {join_msg}")
        cleanup_user_temp(user_id)
        return STATE_IDLE
    
    await update.message.reply_text(f"✅ Files joined successfully!\n\n⏳ Processing your request...")
    
    # Now route to the appropriate handler with the joined file
    operation = context.user_data.get('large_file_operation')
    
    # Store joined path and proceed with the original operation
    if operation == 'analyze':
        return await process_analyze_with_joined(update, context, joined_path)
    elif operation in ['extract_me', 'extract_bios']:
        return await process_extract_with_joined(update, context, joined_path, operation)
    elif operation == 'build':
        context.user_data['build_bios'] = joined_path
        return await continue_build_after_join(update, context, joined_path)
    elif operation == 'replace':
        context.user_data['replace_original'] = joined_path
        return await continue_replace_after_join(update, context, joined_path)
    elif operation == 'dmi_source':
        return await process_dmi_source_with_joined(update, context, joined_path)
    elif operation == 'dmi_target':
        return await process_dmi_target_with_joined(update, context, joined_path)
    
    cleanup_user_temp(user_id)
    return STATE_IDLE


# Helper functions for processing joined files
async def process_analyze_with_joined(update: Update, context: ContextTypes.DEFAULT_TYPE, file_path: str):
    """Process analyze operation with joined file"""
    user_id = update.effective_user.id
    result, err = run_me_analyzer(MEA_PATH, file_path, TEMP_PATH)
    
    if not err:
        report = (
            f"📊 <b>ME Analysis Result:</b>\n"
            f"📦 Version: <code>{esc(result.get('version', 'N/A'))}</code>\n"
            f"🏷️ SKU: <code>{esc(result.get('sku', 'N/A'))}</code>\n"
            f"🔧 FIT Version: <code>{esc(result.get('fit_ver', 'N/A'))}</code>\n"
            f"💾 Size: <code>{esc(result.get('size', 'N/A'))}</code>\n"
            f"⚖️ State: <code>{esc(result.get('state', 'N/A'))}</code>"
        )
        await update.message.reply_text(report, parse_mode='HTML')
        stats = stats_record_build()
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ Analysis error: {err}")
    
    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


async def process_extract_with_joined(update: Update, context: ContextTypes.DEFAULT_TYPE, file_path: str, operation: str):
    """Process extract operation with joined file"""
    user_id = update.effective_user.id
    orig_name = "joined_file.bin"
    
    if operation == 'extract_me':
        out_name = f"ME_REGION_{orig_name}"
        out_path = temp_path(f"u{user_id}_me_out.bin")
        ok, msg = extract_me_region(file_path, out_path)
    else:  # extract_bios
        out_name = f"BIOS_REGION_{orig_name}"
        out_path = temp_path(f"u{user_id}_bios_out.bin")
        ok, msg = extract_bios_region(file_path, out_path)
    
    if ok:
        await update.message.reply_text(f"✅ {msg}")
        
        if operation == 'extract_bios':
            await update.message.reply_text("🔍 <b>Analyzing ME firmware...</b>", parse_mode='HTML')
            result, err = run_me_analyzer(MEA_PATH, file_path, TEMP_PATH)
            
            if not err:
                report = (
                    f"📊 <b>ME Analysis Result:</b>\n"
                    f"📦 Version: <code>{esc(result.get('version', 'N/A'))}</code>\n"
                    f"🏷️ SKU: <code>{esc(result.get('sku', 'N/A'))}</code>\n"
                    f"🔧 FIT Version: <code>{esc(result.get('fit_ver', 'N/A'))}</code>\n"
                    f"💾 Size: <code>{esc(result.get('size', 'N/A'))}</code>\n"
                    f"⚖️ State: <code>{esc(result.get('state', 'N/A'))}</code>"
                )
                await update.message.reply_text(report, parse_mode='HTML')
        
        await send_file_to_user(update, context, out_path, caption=f"📦 {out_name}")
        stats = stats_record_build()
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}")
    
    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


async def continue_build_after_join(update: Update, context: ContextTypes.DEFAULT_TYPE, joined_path: str):
    """Continue build operation after joining files"""
    await update.message.reply_text("🔍 Analyzing source BIOS to filter ME list...")
    result, err = run_me_analyzer(MEA_PATH, joined_path, TEMP_PATH)
    
    me_version = 'N/A'
    me_sku = 'N/A'
    fit_version = 'N/A'
    
    if not err:
        me_version = result.get('version', 'N/A')
        me_sku = result.get('sku', 'N/A')
        fit_version = result.get('fit_ver', 'N/A')
        me_size = result.get('size', 'N/A')
        me_state = result.get('state', 'N/A')
        context.user_data['detected_me_version'] = me_version
        context.user_data['detected_sku'] = me_sku
        context.user_data['detected_fit_version'] = fit_version
        
        analysis_report = (
            f"📊 <b>ME Analysis Result:</b>\n"
            f"📦 Version: <code>{esc(me_version)}</code>\n"
            f"🏷️ SKU: <code>{esc(me_sku)}</code>\n"
            f"🔧 FIT Version: <code>{esc(fit_version)}</code>\n"
            f"💾 Size: <code>{esc(me_size)}</code>\n"
            f"⚖️ State: <code>{esc(me_state)}</code>"
        )
        await update.message.reply_text(analysis_report, parse_mode='HTML')
    
    me_files = find_me_files_in_repo(ME_REPO_PATH)
    if me_files:
        filtered = filter_me_files_by_version_sku(me_files, me_version, me_sku, limit=5)
        context.user_data['me_files_list'] = filtered
        
        lines = []
        for i, fname in enumerate(filtered, 1):
            fpath = os.path.join(ME_REPO_PATH, fname)
            try:
                size_str = f"{os.path.getsize(fpath) / (1024*1024):.2f} MB"
            except Exception:
                size_str = "? MB"
            lines.append(f"  {i}. 📄 <code>{esc(fname)}</code>  {esc(size_str)}")
        
        await update.message.reply_text(
            f"✅ BIOS received and joined successfully!\n\n"
            f"📁 <b>Matching ME files (top 5):</b>\n" + "\n".join(lines) + "\n\n"
            f"🔢 Reply with the number of the ME file to use\n"
            f"📎 Or send a ME file directly as an attachment.\n\n"
            f"Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_ME_SELECTION
    else:
        await update.message.reply_text(
            f"✅ BIOS received and joined successfully!\n\n"
            "📭 No ME files found in repository.\n\n"
            "📎 Please send a ME region file (.bin) directly.\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_BUILD_ME


async def continue_replace_after_join(update: Update, context: ContextTypes.DEFAULT_TYPE, joined_path: str):
    """Continue replace operation after joining original BIOS"""
    await update.message.reply_text("🔍 Analyzing original BIOS...")
    result, err = run_me_analyzer(MEA_PATH, joined_path, TEMP_PATH)
    
    me_version = 'N/A'
    me_sku = 'N/A'
    fit_version = 'N/A'
    
    if not err:
        me_version = result.get('version', 'N/A')
        me_sku = result.get('sku', 'N/A')
        fit_version = result.get('fit_ver', 'N/A')
        context.user_data['detected_me_version'] = me_version
        context.user_data['detected_sku'] = me_sku
        context.user_data['detected_fit_version'] = fit_version
        
        await update.message.reply_text(
            f"✅ Original BIOS joined and loaded successfully!\n"
            f"📊 Detected ME: <code>{esc(me_version)}</code> · SKU: <code>{esc(me_sku)}</code>\n\n"
            "📎 Step 2 — Now send the new <b>BIOS region</b> file (.bin)\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
    else:
        await update.message.reply_text(
            f"✅ Original BIOS joined and loaded successfully!\n"
            f"⚠️ Could not analyze ME (will show full ME list).\n\n"
            "📎 Step 2 — Now send the new <b>BIOS region</b> file (.bin)\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
    
    return STATE_WAIT_REPLACE_BIOS_REGION


async def process_dmi_source_with_joined(update: Update, context: ContextTypes.DEFAULT_TYPE, file_path: str):
    """Process DMI source with joined file"""
    user_id = update.effective_user.id
    ok, msg, fields, wkey = scan_dmi(file_path)
    
    if not ok:
        await update.message.reply_text(f"❌ {msg}")
        cleanup_user_temp(user_id)
        return STATE_IDLE
    
    context.user_data['dmi_source'] = file_path
    
    report = f"✅ SOURCE BIOS joined and loaded successfully!\n\n"
    report += "📋 <b>DMI Fields Found:</b>\n" + "─" * 30 + "\n"
    for field in fields:
        if field['value']:
            report += f"<b>{field['name']}:</b>\n<code>{field['value']}</code>\n"
    if wkey:
        report += f"\n🔑 <b>Windows Key:</b> <code>{wkey}</code>"
    report += "\n\n📏 Is your TARGET BIOS also larger than 16 MB?"
    
    await update.message.reply_text(report, parse_mode='HTML')
    
    # Ask about target file size
    context.user_data['pending_operation'] = 'dmi_target'
    context.user_data['pending_file_type'] = 'TARGET BIOS'
    
    keyboard = [
        [InlineKeyboardButton("✅ No, under 16 MB", callback_data="size_under_dmi_target")],
        [InlineKeyboardButton("⚠️ Yes, over 16 MB", callback_data="size_over_dmi_target")],
    ]
    
    await update.message.reply_text(
        f"📏 <b>Target File Size Check</b>\n\n"
        f"Is your TARGET BIOS file <b>larger than 16 MB</b>?",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    return STATE_ASK_SIZE_CHECK


async def process_dmi_target_with_joined(update: Update, context: ContextTypes.DEFAULT_TYPE, file_path: str):
    """Process DMI target with joined file"""
    user_id = update.effective_user.id
    
    await update.message.reply_text("⏳ Patching DMI... please wait.")
    
    source_path = context.user_data.get('dmi_source')
    out_path = temp_path(f"u{user_id}_dmi_patched.bin")
    ok, msg, _ = patch_dmi(source_path, file_path, out_path)
    
    if ok:
        await update.message.reply_text(f"✅ {msg}")
        await send_file_to_user(update, context, out_path, caption="📋 DMI Patched BIOS")
        stats = stats_record_build()
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}")
    
    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  ANALYZE ME
# ════════════════════════════════════════════════════════════

async def cmd_analyze(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['action'] = 'analyze'
    await update.message.reply_text(
        "🔍 <b>ME Firmware Analyzer</b>\n\n"
        "This will analyze your BIOS and show detailed\n"
        "ME (Management Engine) firmware information.\n\n"
        "Let's check your file size first...",
        parse_mode='HTML'
    )
    return await ask_file_size(update, context, 'analyze', 'BIOS')


async def handle_analyze_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ Analyzing firmware... please wait.")

    user_id = update.effective_user.id
    path, orig_name = await download_file(update, context, "analyze")
    if not path:
        await update.message.reply_text("❌ Could not download file.")
        cleanup_user_temp(user_id)
        return STATE_IDLE

    result, err = run_me_analyzer(MEA_PATH, path, TEMP_PATH)

    if err:
        await update.message.reply_text(f"❌ Analysis failed:\n{err}")
    else:
        state_icon = "✅" if result['state'] not in ['N/A', 'Corrupted'] else "⚠️"
        msg = (
            f"📊 <b>ME Analysis Report</b>\n"
            f"{'─' * 30}\n"
            f"📄 File: <code>{esc(orig_name)}</code>\n\n"
            f"📦 <b>ME Version:</b>  <code>{esc(result['version'])}</code>\n"
            f"🏷️ <b>SKU:</b>         <code>{esc(result['sku'])}</code>\n"
            f"🔧 <b>FIT Version:</b> <code>{esc(result['fit_ver'])}</code>\n"
            f"💾 <b>Size:</b>        <code>{esc(result['size'])}</code>\n"
            f"{state_icon} <b>State:</b>       <code>{esc(result['state'])}</code>\n\n"
            f"💡 Use /getme to find a matching clean ME file."
        )
        await update.message.reply_text(msg, parse_mode='HTML')
        
        # Add milestone stats for successful analysis
        stats = stats_record_build()
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  EXTRACT ME / BIOS REGION
# ════════════════════════════════════════════════════════════

async def cmd_extract_me(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['action'] = 'extract_me'
    await update.message.reply_text(
        "📦 <b>Extract ME Region</b>\n\n"
        "This will extract the ME region from your BIOS file.\n\n"
        "Let's check your file size first...",
        parse_mode='HTML'
    )
    return await ask_file_size(update, context, 'extract_me', 'BIOS')


async def cmd_extract_bios(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['action'] = 'extract_bios'
    await update.message.reply_text(
        "💾 <b>Extract BIOS Region</b>\n\n"
        "This will extract the BIOS region from your full BIOS file.\n\n"
        "Let's check your file size first...",
        parse_mode='HTML'
    )
    return await ask_file_size(update, context, 'extract_bios', 'BIOS')


async def handle_extract_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    action  = context.user_data.get('action', 'extract_me')
    user_id = update.effective_user.id

    await update.message.reply_text("⏳ Processing... please wait.")

    path, orig_name = await download_file(update, context, "source")
    if not path:
        await update.message.reply_text("❌ Could not download file.")
        cleanup_user_temp(user_id)
        return STATE_IDLE

    if action == 'extract_me':
        out_name = f"ME_REGION_{orig_name}"
        out_path = temp_path(f"u{user_id}_me_out.bin")
        ok, msg  = extract_me_region(path, out_path)
    else:
        out_name = f"BIOS_REGION_{orig_name}"
        out_path = temp_path(f"u{user_id}_bios_out.bin")
        ok, msg  = extract_bios_region(path, out_path)

    if ok:
        await update.message.reply_text(f"✅ {msg}")
        
        # Run ME Analysis on source file for extract_bios operation
        if action == 'extract_bios':
            await update.message.reply_text("🔍 <b>Analyzing ME firmware...</b>", parse_mode='HTML')
            result, err = run_me_analyzer(MEA_PATH, path, TEMP_PATH)
            
            if not err:
                me_version = result.get('version', 'N/A')
                me_sku = result.get('sku', 'N/A')
                fit_version = result.get('fit_ver', 'N/A')
                me_size = result.get('size', 'N/A')
                me_state = result.get('state', 'N/A')
                
                report = (
                    f"📊 <b>ME Analysis Result:</b>\n"
                    f"📦 Version: <code>{esc(me_version)}</code>\n"
                    f"🏷️ SKU: <code>{esc(me_sku)}</code>\n"
                    f"🔧 FIT Version: <code>{esc(fit_version)}</code>\n"
                    f"💾 Size: <code>{esc(me_size)}</code>\n"
                    f"⚖️ State: <code>{esc(me_state)}</code>"
                )
                await update.message.reply_text(report, parse_mode='HTML')
            else:
                await update.message.reply_text(
                    f"⚠️ ME Analysis could not complete.\nError: {err}",
                    parse_mode='HTML'
                )
        
        await send_file_to_user(update, context, out_path, caption=f"📦 {out_name}")
        
        # Add milestone stats for successful extraction
        stats = stats_record_build()
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}")

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  SMART JOIN (DUAL CHIP)
# ════════════════════════════════════════════════════════════

async def cmd_join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['action'] = 'join'
    await update.message.reply_text(
        "🔗 <b>Smart Join — Dual Chip Files</b>\n\n"
        "The bot auto-detects chip order by scanning flash\n"
        "descriptors — just send both files, order doesn't matter.\n\n"
        "Steps after joining:\n"
        "  1️⃣ Join two chip files (auto-ordered)\n"
        "  2️⃣ Auto-analyze ME firmware\n"
        "  3️⃣ Select matching ME file from repo\n"
        "  4️⃣ Build & deliver clean BIOS\n\n"
        f"⚠️ Max file size per chip: {MAX_FILE_SIZE_MB} MB\n\n"
        "📎 Send <b>FIRST</b> chip file (.bin)\n\n"
        "Send /cancel to abort.",
        parse_mode='HTML'
    )
    return STATE_WAIT_JOIN_1


async def handle_join_file1(update: Update, context: ContextTypes.DEFAULT_TYPE):
    path, orig_name = await download_file(update, context, "chip1")
    if not path:
        return STATE_IDLE

    context.user_data['join_file1'] = path
    await update.message.reply_text(
        f"✅ First chip received: <code>{esc(orig_name)}</code>\n\n"
        f"📎 Now send <b>SECOND</b> chip file (.bin)",
        parse_mode='HTML'
    )
    return STATE_WAIT_JOIN_2


async def handle_join_file2(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    path, _ = await download_file(update, context, "chip2")
    if not path:
        return STATE_IDLE

    await update.message.reply_text("⏳ <b>Joining dual chips...</b>", parse_mode='HTML')
    file1       = context.user_data.get('join_file1')
    joined_path = temp_path(f"u{user_id}_joined.bin")

    ok, join_msg = smart_join(file1, path, joined_path)
    if not ok:
        await update.message.reply_text(f"❌ Join failed: {join_msg}")
        cleanup_user_temp(user_id)
        return STATE_IDLE

    context.user_data['joined_path'] = joined_path

    await update.message.reply_text("🔍 <b>Moving to ME Analysis...</b>", parse_mode='HTML')
    result, err = run_me_analyzer(MEA_PATH, joined_path, TEMP_PATH)

    me_version = 'N/A'
    me_sku     = 'N/A'

    if not err:
        me_version = result.get('version', 'N/A')
        me_sku     = result.get('sku', 'N/A')
        context.user_data['detected_me_version'] = me_version
        context.user_data['detected_sku']        = me_sku
        context.user_data['detected_fit_ver']    = result.get('fit_ver', 'N/A')
        report = (
            f"📊 <b>ME Analysis Result (Combined File):</b>\n"
            f"📦 Version: <code>{esc(me_version)}</code>\n"
            f"🏷️ SKU: <code>{esc(me_sku)}</code>\n"
            f"🔧 FIT Version: <code>{esc(result['fit_ver'])}</code>\n"
            f"💾 Size: <code>{esc(result.get('size', 'N/A'))}</code>\n"
            f"⚖️ State: <code>{esc(result['state'])}</code>"
        )
        await update.message.reply_text(report, parse_mode='HTML')
    else:
        await update.message.reply_text(
            f"⚠️ Analysis failed, but join was successful. Proceeding with caution.\n"
            f"Error: {err}"
        )

    return await _present_me_selection_for_join(update, context, me_version, me_sku)


async def _present_me_selection_for_join(update, context, me_version, me_sku):
    user_id  = update.effective_user.id
    me_files = find_me_files_in_repo(ME_REPO_PATH)

    if me_files:
        filtered = filter_me_files_by_version_sku(me_files, me_version, me_sku, limit=5)
        context.user_data['me_files_list_join'] = filtered

        lines = []
        for i, fname in enumerate(filtered, 1):
            fpath = os.path.join(ME_REPO_PATH, fname)
            try:
                size_str = f"{os.path.getsize(fpath) / (1024*1024):.2f} MB"
            except Exception:
                size_str = "? MB"
            lines.append(f"  {i}. 📄 <code>{esc(fname)}</code>  {esc(size_str)}")

        ver_display = esc(me_version[:5] if me_version != 'N/A' else 'any')
        sku_display = esc(me_sku)
        repo_msg = (
            f"📁 <b>Select ME Region to Build Clean BIOS:</b>\n"
            f"Filtered: version <code>{ver_display}</code> | SKU <code>{sku_display}</code> | top 5 matches\n\n"
            + "\n".join(lines) +
            f"\n\n🔢 Reply with the number to select,\n"
            f"📎 or attach a .bin file directly."
        )
        await update.message.reply_text(repo_msg, parse_mode='HTML')
        return STATE_WAIT_JOIN_ME_SELECTION
    else:
        await update.message.reply_text(
            "📭 No ME files found in repository.\n\n"
            "📎 Please send a ME region file (.bin) to complete the build.\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
        context.user_data['build_bios'] = context.user_data.get('joined_path')
        return STATE_WAIT_BUILD_ME


async def handle_join_me_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle ME selection (number or file) after join+analyze flow."""
    if update.message.document:
        # User sent a file directly — treat it as the ME file
        return await _do_build_with_me_file(update, context, from_join=True)

    text     = (update.message.text or "").strip()
    me_files = context.user_data.get('me_files_list_join', [])

    if not text.isdigit():
        await update.message.reply_text(
            "⚠️ Please enter a <b>number</b> from the list, or send the ME file directly.\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_JOIN_ME_SELECTION

    idx = int(text)
    if idx < 1 or idx > len(me_files):
        await update.message.reply_text(
            f"⚠️ Invalid. Enter a number between <code>1</code> and <code>{len(me_files)}</code>.",
            parse_mode='HTML'
        )
        return STATE_WAIT_JOIN_ME_SELECTION

    selected_fname = me_files[idx - 1]
    me_path        = os.path.join(ME_REPO_PATH, selected_fname)

    if not os.path.exists(me_path):
        await update.message.reply_text(
            f"❌ File not found on disk: <code>{esc(selected_fname)}</code>\n"
            "Please send the ME file as an attachment instead.",
            parse_mode='HTML'
        )
        return STATE_WAIT_BUILD_ME

    user_id   = update.effective_user.id
    bios_path = context.user_data.get('joined_path')
    me_ver    = context.user_data.get('detected_me_version', 'N/A')
    fit_ver   = context.user_data.get('detected_fit_ver', 'N/A')

    # Use FIT version (not ME version) to select the correct FIT tool
    fit_exe, fit_ver_used, fit_reason = find_fit_exe_for_version(FIT_REPO_PATH, fit_ver)
    if not fit_exe:
        await update.message.reply_text(
            f"❌ FIT.exe not found in: {FIT_REPO_PATH}\nPlease add the FIT tool."
        )
        cleanup_user_temp(user_id)
        return STATE_IDLE

    await update.message.reply_text(
        f"✅ Selected: <code>{esc(selected_fname)}</code>\n"
        f"🔧 FIT: <code>{esc(fit_ver_used)}</code> <i>({esc(fit_reason)})</i>\n\n"
        "⏳ Building clean BIOS... please wait.",
        parse_mode='HTML'
    )

    ok, result_path, msg = build_with_fit(fit_exe, bios_path, me_path, TEMP_PATH)

    if ok and result_path:
        size_mb = os.path.getsize(result_path) / (1024 * 1024)
        stats = stats_record_build()
        await update.message.reply_text(f"✅ <b>BIOS Build Successful!</b>", parse_mode='HTML')
        await send_file_to_user(
            update, context, result_path,
            caption=f"🔨 Clean BIOS — {size_mb:.2f} MB\nME: {selected_fname}"
        )
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ Build failed:\n{msg}")

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  BUILD CLEAN BIOS WITH FIT
# ════════════════════════════════════════════════════════════

async def cmd_build(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['action'] = 'build'
    await update.message.reply_text(
        "🔨 <b>Build Clean BIOS with FIT</b>\n\n"
        "This will rebuild your BIOS with a clean ME region.\n\n"
        "Let's check your source BIOS file size first...",
        parse_mode='HTML'
    )
    return await ask_file_size(update, context, 'build', 'SOURCE BIOS')


async def handle_build_bios(update: Update, context: ContextTypes.DEFAULT_TYPE):
    path, orig_name = await download_file(update, context, "build_bios")
    if not path:
        return STATE_IDLE

    context.user_data['build_bios'] = path

    # Run ME Analyzer on source BIOS to get version/sku for filtering
    await update.message.reply_text("🔍 Analyzing source BIOS to filter ME list...")
    result, err = run_me_analyzer(MEA_PATH, path, TEMP_PATH)
    me_version = 'N/A'
    me_sku     = 'N/A'
    fit_version = 'N/A'
    if not err:
        me_version = result.get('version', 'N/A')
        me_sku     = result.get('sku', 'N/A')
        fit_version = result.get('fit_ver', 'N/A')
        me_size = result.get('size', 'N/A')
        me_state = result.get('state', 'N/A')
        context.user_data['detected_me_version'] = me_version
        context.user_data['detected_sku']        = me_sku
        context.user_data['detected_fit_version'] = fit_version
        
        # Display ME Analysis Result window
        analysis_report = (
            f"📊 <b>ME Analysis Result:</b>\n"
            f"📦 Version: <code>{esc(me_version)}</code>\n"
            f"🏷️ SKU: <code>{esc(me_sku)}</code>\n"
            f"🔧 FIT Version: <code>{esc(fit_version)}</code>\n"
            f"💾 Size: <code>{esc(me_size)}</code>\n"
            f"⚖️ State: <code>{esc(me_state)}</code>"
        )
        await update.message.reply_text(analysis_report, parse_mode='HTML')

    me_files = find_me_files_in_repo(ME_REPO_PATH)
    if me_files:
        filtered = filter_me_files_by_version_sku(me_files, me_version, me_sku, limit=5)
        context.user_data['me_files_list'] = filtered

        lines = []
        for i, fname in enumerate(filtered, 1):
            fpath = os.path.join(ME_REPO_PATH, fname)
            try:
                size_str = f"{os.path.getsize(fpath) / (1024*1024):.2f} MB"
            except Exception:
                size_str = "? MB"
            lines.append(f"  {i}. 📄 <code>{esc(fname)}</code>  {esc(size_str)}")

        await update.message.reply_text(
            f"✅ BIOS received: <code>{esc(orig_name)}</code>\n\n"
            f"📁 <b>Matching ME files (top 5):</b>\n" + "\n".join(lines) + "\n\n"
            f"🔢 Reply with the number of the ME file to use\n"
            f"📎 Or send a ME file directly as an attachment.\n\n"
            f"Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_ME_SELECTION
    else:
        await update.message.reply_text(
            f"✅ BIOS received: <code>{esc(orig_name)}</code>\n\n"
            "📭 No ME files found in repository.\n\n"
            "📎 Please send a ME region file (.bin) directly.\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_BUILD_ME


async def handle_me_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle user typing an index number to select a ME file."""
    if update.message.document:
        return await handle_build_me(update, context)

    text     = (update.message.text or "").strip()
    me_files = context.user_data.get('me_files_list', [])

    if not text.isdigit():
        await update.message.reply_text(
            "⚠️ Please enter a <b>number</b> from the list, or send the ME file directly.\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_ME_SELECTION

    idx = int(text)
    if idx < 1 or idx > len(me_files):
        await update.message.reply_text(
            f"⚠️ Invalid. Enter a number between <code>1</code> and <code>{len(me_files)}</code>.",
            parse_mode='HTML'
        )
        return STATE_WAIT_ME_SELECTION

    selected_fname = me_files[idx - 1]
    me_path        = os.path.join(ME_REPO_PATH, selected_fname)

    if not os.path.exists(me_path):
        await update.message.reply_text(
            f"❌ File not found: <code>{esc(selected_fname)}</code>\nSend the ME file as an attachment.",
            parse_mode='HTML'
        )
        return STATE_WAIT_BUILD_ME

    user_id   = update.effective_user.id
    bios_path = context.user_data.get('build_bios')
    me_ver    = context.user_data.get('detected_me_version', 'N/A')
    fit_ver   = context.user_data.get('detected_fit_version', 'N/A')

    # Use FIT version (not ME version) to select the correct FIT tool
    fit_exe, fit_ver_used, fit_reason = find_fit_exe_for_version(FIT_REPO_PATH, fit_ver)
    if not fit_exe:
        await update.message.reply_text(
            f"❌ FIT.exe not found in: {FIT_REPO_PATH}"
        )
        cleanup_user_temp(user_id)
        return STATE_IDLE

    size_mb = os.path.getsize(me_path) / (1024 * 1024)
    await update.message.reply_text(
        f"✅ Selected: <code>{esc(selected_fname)}</code> _({size_mb:.2f} MB)_\n"
        f"🔧 FIT: <code>{esc(fit_ver_used)}</code> <i>({esc(fit_reason)})</i>\n\n"
        "⏳ Building clean BIOS... this may take a minute.",
        parse_mode='HTML'
    )

    ok, result_path, msg = build_with_fit(fit_exe, bios_path, me_path, TEMP_PATH)

    if ok and result_path:
        out_size_mb = os.path.getsize(result_path) / (1024 * 1024)
        stats = stats_record_build()
        await update.message.reply_text(f"✅ <b>BIOS Build Successful!</b>", parse_mode='HTML')
        await send_file_to_user(
            update, context, result_path,
            caption=f"🔨 Clean BIOS — {out_size_mb:.2f} MB\nME: {selected_fname}"
        )
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}")

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


async def handle_build_me(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle direct ME file attachment for build."""
    user_id = update.effective_user.id
    path, orig_name = await download_file(update, context, "build_me")
    if not path:
        cleanup_user_temp(user_id)
        return STATE_IDLE

    await update.message.reply_text("⏳ Building clean BIOS... this may take a minute.")

    bios_path = context.user_data.get('build_bios')
    me_ver    = context.user_data.get('detected_me_version', 'N/A')
    fit_ver   = context.user_data.get('detected_fit_version', 'N/A')
    
    # Use FIT version (not ME version) to select the correct FIT tool
    fit_exe, fit_ver_used, fit_reason = find_fit_exe_for_version(FIT_REPO_PATH, fit_ver)

    if not fit_exe:
        await update.message.reply_text(f"❌ FIT.exe not found in: {FIT_REPO_PATH}")
        cleanup_user_temp(user_id)
        return STATE_IDLE

    ok, result_path, msg = build_with_fit(fit_exe, bios_path, path, TEMP_PATH)

    if ok and result_path:
        size_mb = os.path.getsize(result_path) / (1024 * 1024)
        stats = stats_record_build()
        await update.message.reply_text(f"✅ <b>BIOS Build Successful!</b>", parse_mode='HTML')
        await send_file_to_user(
            update, context, result_path,
            caption=f"🔨 Clean BIOS — {size_mb:.2f} MB"
        )
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}")

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  REPLACE BIOS + ME REGION  (NEW FEATURE)
# ════════════════════════════════════════════════════════════

async def cmd_replace(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['action'] = 'replace'
    await update.message.reply_text(
        "🔄 <b>Replace BIOS + ME Region</b>\n\n"
        "This replaces both BIOS and ME regions in one pass:\n"
        "  1️⃣ Check original BIOS file size\n"
        "  2️⃣ Send original full BIOS image\n"
        "  3️⃣ Send new BIOS region file\n"
        "  4️⃣ Select ME region from repo (or send directly)\n"
        "  5️⃣ Bot builds and delivers the final image\n\n"
        "Let's start by checking your original BIOS file size...",
        parse_mode='HTML'
    )
    return await ask_file_size(update, context, 'replace', 'ORIGINAL BIOS')


async def handle_replace_original(update: Update, context: ContextTypes.DEFAULT_TYPE):
    path, orig_name = await download_file(update, context, "rep_orig")
    if not path:
        return STATE_IDLE

    context.user_data['replace_original'] = path

    # Analyze to get ME version + SKU for later filtering
    await update.message.reply_text("🔍 Analyzing original BIOS...")
    result, err = run_me_analyzer(MEA_PATH, path, TEMP_PATH)
    me_version = 'N/A'
    me_sku     = 'N/A'
    fit_version = 'N/A'
    if not err:
        me_version = result.get('version', 'N/A')
        me_sku     = result.get('sku', 'N/A')
        fit_version = result.get('fit_ver', 'N/A')
        context.user_data['detected_me_version'] = me_version
        context.user_data['detected_sku']        = me_sku
        context.user_data['detected_fit_version'] = fit_version
        await update.message.reply_text(
            f"✅ Original BIOS loaded: <code>{esc(orig_name)}</code>\n"
            f"📊 Detected ME: <code>{esc(me_version)}</code> · SKU: <code>{esc(me_sku)}</code>\n\n"
            "📎 Step 2 — Now send the new <b>BIOS region</b> file (.bin)\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
    else:
        await update.message.reply_text(
            f"✅ Original BIOS loaded: <code>{esc(orig_name)}</code>\n"
            f"⚠️ Could not analyze ME (will show full ME list).\n\n"
            "📎 Step 2 — Now send the new <b>BIOS region</b> file (.bin)\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
    return STATE_WAIT_REPLACE_BIOS_REGION


async def handle_replace_bios_region(update: Update, context: ContextTypes.DEFAULT_TYPE):
    path, orig_name = await download_file(update, context, "rep_bios")
    if not path:
        return STATE_IDLE

    context.user_data['replace_bios_region'] = path
    me_version = context.user_data.get('detected_me_version', 'N/A')
    me_sku     = context.user_data.get('detected_sku', 'N/A')
    fit_version = context.user_data.get('detected_fit_version', 'N/A')
    
    # Get original path to re-run analysis for display
    orig_path = context.user_data.get('replace_original')
    if orig_path and me_version != 'N/A':
        # Display ME Analysis Result window
        await update.message.reply_text("🔍 <b>ME Analysis Result:</b>", parse_mode='HTML')
        result, err = run_me_analyzer(MEA_PATH, orig_path, TEMP_PATH)
        
        if not err:
            me_size = result.get('size', 'N/A')
            me_state = result.get('state', 'N/A')
            
            analysis_report = (
                f"📊 <b>ME Analysis Result:</b>\n"
                f"📦 Version: <code>{esc(me_version)}</code>\n"
                f"🏷️ SKU: <code>{esc(me_sku)}</code>\n"
                f"🔧 FIT Version: <code>{esc(fit_version)}</code>\n"
                f"💾 Size: <code>{esc(me_size)}</code>\n"
                f"⚖️ State: <code>{esc(me_state)}</code>"
            )
            await update.message.reply_text(analysis_report, parse_mode='HTML')

    me_files = find_me_files_in_repo(ME_REPO_PATH)
    if me_files:
        filtered = filter_me_files_by_version_sku(me_files, me_version, me_sku, limit=5)
        context.user_data['me_files_list'] = filtered

        lines = []
        for i, fname in enumerate(filtered, 1):
            fpath = os.path.join(ME_REPO_PATH, fname)
            try:
                size_str = f"{os.path.getsize(fpath) / (1024*1024):.2f} MB"
            except Exception:
                size_str = "? MB"
            lines.append(f"  {i}. 📄 <code>{esc(fname)}</code>  {esc(size_str)}")

        ver_disp = esc(me_version[:5] if me_version != 'N/A' else 'any')
        await update.message.reply_text(
            f"✅ BIOS region received: <code>{esc(orig_name)}</code>\n\n"
            f"📁 <b>Step 3 — Select ME region:</b>\n"
            f"Filtered: version <code>{ver_disp}</code> | SKU <code>{esc(me_sku)}</code>\n\n"
            + "\n".join(lines) + "\n\n"
            "🔢 Reply with the number, or 📎 send ME file directly.\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_REPLACE_ME_SELECTION
    else:
        await update.message.reply_text(
            f"✅ BIOS region received: <code>{esc(orig_name)}</code>\n\n"
            "📭 No ME files in repository.\n\n"
            "📎 Step 3 — Please send the ME region file (.bin) directly.\n\n"
            "Send /cancel to abort.",
            parse_mode='HTML'
        )
        return STATE_WAIT_REPLACE_ME_SELECTION


async def handle_replace_me_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle ME selection (number or direct file) for the replace flow."""
    user_id    = update.effective_user.id
    me_version = context.user_data.get('detected_me_version', 'N/A')
    fit_version = context.user_data.get('detected_fit_version', 'N/A')
    orig_path  = context.user_data.get('replace_original')
    bios_path  = context.user_data.get('replace_bios_region')

    # Resolve ME path
    if update.message.document:
        me_path, me_name = await download_file(update, context, "rep_me")
        if not me_path:
            return STATE_IDLE
    else:
        text     = (update.message.text or "").strip()
        me_files = context.user_data.get('me_files_list', [])

        if not text.isdigit():
            await update.message.reply_text(
                "⚠️ Enter a number from the list, or send the ME file directly.\n"
                "Send /cancel to abort.",
                parse_mode='HTML'
            )
            return STATE_WAIT_REPLACE_ME_SELECTION

        idx = int(text)
        if idx < 1 or idx > len(me_files):
            await update.message.reply_text(
                f"⚠️ Invalid. Enter 1–{len(me_files)}.",
                parse_mode='HTML'
            )
            return STATE_WAIT_REPLACE_ME_SELECTION

        me_name = me_files[idx - 1]
        me_path = os.path.join(ME_REPO_PATH, me_name)
        if not os.path.exists(me_path):
            await update.message.reply_text(
                f"❌ File not found: <code>{esc(me_name)}</code>. Send as attachment.",
                parse_mode='HTML'
            )
            return STATE_WAIT_REPLACE_ME_SELECTION

    # Use FIT version (not ME version) to select the correct FIT tool
    fit_exe, fit_ver_used, fit_reason = find_fit_exe_for_version(FIT_REPO_PATH, fit_version)
    if not fit_exe:
        await update.message.reply_text(f"❌ FIT.exe not found in: {FIT_REPO_PATH}")
        cleanup_user_temp(user_id)
        return STATE_IDLE

    await update.message.reply_text(
        f"✅ ME selected: <code>{esc(me_name)}</code>\n"
        f"🔧 FIT: <code>{esc(fit_ver_used)}</code> <i>({esc(fit_reason)})</i>\n\n"
        "⏳ Building final BIOS with replaced BIOS + ME regions...\n"
        "This may take a minute.",
        parse_mode='HTML'
    )

    # build_with_fit takes: source BIOS, ME file, output dir
    # For replace flow: source = original BIOS with new BIOS region pre-patched.
    # If your build_with_fit handles separate bios/me regions natively, adapt accordingly.
    # Here we pass the new BIOS region as source and the ME file separately.
    ok, result_path, msg = build_with_fit(fit_exe, bios_path, me_path, TEMP_PATH)

    if ok and result_path:
        size_mb = os.path.getsize(result_path) / (1024 * 1024)
        stats = stats_record_build()
        await update.message.reply_text(f"✅ <b>BIOS Build Successful!</b>", parse_mode='HTML')
        await send_file_to_user(
            update, context, result_path,
            caption=f"🔄 Replaced BIOS+ME — {size_mb:.2f} MB\nME: {me_name}"
        )
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ Build failed:\n{msg}")

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  SHARED BUILD HELPER
# ════════════════════════════════════════════════════════════

async def _do_build_with_me_file(update: Update, context: ContextTypes.DEFAULT_TYPE, from_join: bool = False):
    """Common path: user sent a ME .bin file directly during a build flow."""
    user_id = update.effective_user.id
    path, orig_name = await download_file(update, context, "build_me_direct")
    if not path:
        return STATE_IDLE

    await update.message.reply_text("⏳ Building clean BIOS... please wait.")

    if from_join:
        bios_path = context.user_data.get('joined_path')
    else:
        bios_path = context.user_data.get('build_bios')

    me_ver  = context.user_data.get('detected_me_version', 'N/A')
    fit_ver = context.user_data.get('detected_fit_version' if not from_join else 'detected_fit_ver', 'N/A')
    
    # Use FIT version (not ME version) to select the correct FIT tool
    fit_exe, fit_ver_used, fit_reason = find_fit_exe_for_version(FIT_REPO_PATH, fit_ver)
    if not fit_exe:
        await update.message.reply_text(f"❌ FIT.exe not found in: {FIT_REPO_PATH}")
        cleanup_user_temp(user_id)
        return STATE_IDLE

    ok, result_path, msg = build_with_fit(fit_exe, bios_path, path, TEMP_PATH)
    if ok and result_path:
        size_mb = os.path.getsize(result_path) / (1024 * 1024)
        stats = stats_record_build()
        await update.message.reply_text(f"✅ <b>BIOS Build Successful!</b>", parse_mode='HTML')
        await send_file_to_user(
            update, context, result_path,
            caption=f"🔨 Clean BIOS — {size_mb:.2f} MB"
        )
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}")

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  HP DMI COPY
# ════════════════════════════════════════════════════════════

async def cmd_dmi(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['action'] = 'dmi'
    await update.message.reply_text(
        "📋 <b>HP DMI Copy Utility</b>\n\n"
        "Copies Serial Number, UUID, Product Name,\n"
        "Part Number, SKU and all DMI fields\n"
        "from one HP BIOS to another.\n\n"
        "Let's check your SOURCE BIOS file size first...",
        parse_mode='HTML'
    )
    return await ask_file_size(update, context, 'dmi_source', 'SOURCE BIOS')


async def handle_dmi_source(update: Update, context: ContextTypes.DEFAULT_TYPE):
    path, orig_name = await download_file(update, context, "dmi_src")
    if not path:
        return STATE_IDLE

    ok, msg, fields, wkey = scan_dmi(path)
    if not ok:
        await update.message.reply_text(f"❌ {msg}")
        cleanup_user_temp(update.effective_user.id)
        return STATE_IDLE

    context.user_data['dmi_source'] = path

    report = f"✅ SOURCE BIOS loaded: <code>{esc(orig_name)}</code>\n\n"
    report += "📋 <b>DMI Fields Found:</b>\n" + "─" * 30 + "\n"
    for field in fields:
        if field['value']:
            report += f"<b>{field['name']}:</b>\n<code>{field['value']}</code>\n"
    if wkey:
        report += f"\n🔑 <b>Windows Key:</b> <code>{wkey}</code>"
    report += "\n\n📎 Now send <b>TARGET BIOS</b> (new build)."

    await update.message.reply_text(report, parse_mode='HTML')
    return STATE_WAIT_DMI_TARGET


async def handle_dmi_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    path, orig_name = await download_file(update, context, "dmi_tgt")
    if not path:
        return STATE_IDLE

    await update.message.reply_text("⏳ Patching DMI... please wait.")

    source_path = context.user_data.get('dmi_source')
    out_path    = temp_path(f"u{user_id}_dmi_patched.bin")
    ok, msg, _  = patch_dmi(source_path, path, out_path)

    if ok:
        await update.message.reply_text(f"✅ {msg}")
        await send_file_to_user(update, context, out_path, caption="📋 DMI Patched BIOS")
        
        # Add milestone stats for successful DMI patch
        stats = stats_record_build()
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}")

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  WINDOWS KEY UTILITY
# ════════════════════════════════════════════════════════════

async def cmd_wkey(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("🔍 Scan/Extract Key",     callback_data="wkey_scan")],
        [InlineKeyboardButton("💉 Inject Key to Target", callback_data="wkey_inject")],
    ]
    await update.message.reply_text(
        "🔑 <b>Windows Key Utility</b>\n\n"
        "What would you like to do?",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    return STATE_WAIT_WKEY_SOURCE


async def cmd_wkey_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['wkey_action'] = 'scan'
    await update.message.reply_text(
        "🔍 <b>Scan for Windows Key</b>\n\n"
        "📎 Send the BIOS file to scan.\n\n"
        "Send /cancel to abort.",
        parse_mode='HTML'
    )
    return STATE_WAIT_WKEY_SOURCE


async def handle_wkey_source(update: Update, context: ContextTypes.DEFAULT_TYPE):
    path, orig_name = await download_file(update, context, "wkey_src")
    if not path:
        return STATE_IDLE

    ok, msg, key, key_off, block_start = scan_windows_key(path)
    await update.message.reply_text(msg, parse_mode='HTML')

    if ok:
        context.user_data['wkey_source'] = path
        keyboard = [
            [InlineKeyboardButton("💉 Inject to Another BIOS", callback_data="wkey_inject_now")],
            [InlineKeyboardButton("🏠 Back to Menu",           callback_data="cmd_start")],
        ]
        await update.message.reply_text(
            "Would you like to inject this key into another BIOS?",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    else:
        cleanup_user_temp(update.effective_user.id)
        await update.message.reply_text("Use /start to return to menu.")
        return STATE_IDLE

    return STATE_WAIT_WKEY_TARGET


async def handle_wkey_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    path, orig_name = await download_file(update, context, "wkey_tgt")
    if not path:
        return STATE_IDLE

    await update.message.reply_text("⏳ Injecting Windows key... please wait.")

    source_path = context.user_data.get('wkey_source')
    out_path    = temp_path(f"u{user_id}_wkey_patched.bin")
    ok, msg     = copy_windows_key(source_path, path, out_path)

    if ok:
        await update.message.reply_text(msg, parse_mode='HTML')
        await send_file_to_user(update, context, out_path, caption="🔑 Windows Key Patched BIOS")
        
        # Add milestone stats for successful Windows Key injection
        stats = stats_record_build()
        await update.message.reply_text(build_milestone_msg(stats), parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}")

    cleanup_user_temp(user_id)
    await update.message.reply_text("Use /start to return to menu.")
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  ME REPOSITORY
# ════════════════════════════════════════════════════════════

async def cmd_repo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    index = list_all_me_files(INDEX_PATH)
    msg   = format_me_list(index)
    keyboard = []
    if is_admin(update.effective_user.id):
        keyboard.append([InlineKeyboardButton("📤 Upload ME File", callback_data="repo_upload")])
    await update.message.reply_text(
        msg,
        reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None
    )
    return STATE_IDLE


async def cmd_list_me(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await cmd_repo(update, context)


async def cmd_get_me(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Usage: /getme <filename or version>\n\n"
            "Example: /getme 12.0.45\n"
            "Use /listme to see available files."
        )
        return STATE_IDLE

    query   = " ".join(context.args)
    matches = search_me_file(INDEX_PATH, query)

    if not matches:
        await update.message.reply_text(
            f"❌ No ME file found matching: <code>{esc(query)}</code>\n\n"
            f"Use /listme to see all available files.",
            parse_mode='HTML'
        )
        return STATE_IDLE

    await update.message.reply_text(f"📤 Found {len(matches)} match(es). Sending...")
    for name, info in list(matches.items())[:3]:
        file_id = info.get('file_id')
        ver     = info.get('version', 'unknown')
        plat    = info.get('platform', 'unknown')
        try:
            await context.bot.send_document(
                chat_id=update.effective_chat.id,
                document=file_id,
                filename=name,
                caption=f"📄 {name}\nVersion: {ver} | Platform: {plat}"
            )
        except Exception as e:
            await update.message.reply_text(f"❌ Could not send {name}: {e}")

    return STATE_IDLE


async def cmd_upload_me(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admin only command.")
        return STATE_IDLE

    await update.message.reply_text(
        "📤 <b>Upload ME File to Repository</b>\n\n"
        "📎 Send the ME region file (.bin)\n"
        "Filename should contain version info.\n\n"
        "Send /cancel to abort.",
        parse_mode='HTML'
    )
    context.user_data['action'] = 'upload_me'
    return STATE_WAIT_ME_UPLOAD


async def handle_me_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admin only.")
        return STATE_IDLE

    doc = update.message.document
    if not doc:
        await update.message.reply_text("❌ Please send a file.")
        return STATE_WAIT_ME_UPLOAD

    filename = doc.file_name
    file_id  = doc.file_id

    ver_match = re.search(r'\d+.\d+[.\d]*', filename)
    version   = ver_match.group(0) if ver_match else 'unknown'

    store_me_file(INDEX_PATH, ME_REPO_PATH, filename, file_id, version=version)

    await update.message.reply_text(
        f"✅ <b>ME File Stored!</b>\n\n"
        f"📄 Filename: <code>{esc(filename)}</code>\n"
        f"📦 Version: <code>{esc(version)}</code>\n"
        f"🆔 File ID: <code>{esc(file_id)}</code>\n\n"
        f"Users can now download with:\n<code>/getme {version}</code>",
        parse_mode='HTML'
    )
    return STATE_IDLE


async def cmd_delete_me(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admin only command.")
        return STATE_IDLE

    if not context.args:
        await update.message.reply_text(
            "Usage: /deleteme <name>\nUse /listme to see files."
        )
        return STATE_IDLE

    name = " ".join(context.args)
    # Support both old (ok, msg) and new (bool) return signatures
    result = delete_me_file(INDEX_PATH, ME_REPO_PATH, name)
    if isinstance(result, tuple):
        ok, msg = result
    else:
        ok  = result
        msg = f"Deleted: {name}" if ok else f"File not found: {name}"

    if ok:
        await update.message.reply_text(f"✅ {msg}", parse_mode='HTML')
    else:
        await update.message.reply_text(f"❌ {msg}", parse_mode='HTML')
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  FALLBACK
# ════════════════════════════════════════════════════════════

async def unknown_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "❓ I didn't understand that.\n\n"
        "Use /start to see the menu or /help for commands."
    )
    return STATE_IDLE


# ════════════════════════════════════════════════════════════
#  CONVERSATION HANDLER SETUP
# ════════════════════════════════════════════════════════════

def build_conversation():
    common_entry = [
        CommandHandler("start",         start),
        CommandHandler("help",          help_cmd),
        CommandHandler("instructions",  cmd_instructions),
        CommandHandler("analyze",       cmd_analyze),
        CommandHandler("extract_me",    cmd_extract_me),
        CommandHandler("extract_bios",  cmd_extract_bios),
        CommandHandler("join",          cmd_join),
        CommandHandler("build",         cmd_build),
        CommandHandler("replace",       cmd_replace),
        CommandHandler("dmi",           cmd_dmi),
        CommandHandler("wkey",          cmd_wkey),
        CommandHandler("repo",          cmd_repo),
        CommandHandler("listme",        cmd_list_me),
        CommandHandler("getme",         cmd_get_me),
        CommandHandler("uploadme",      cmd_upload_me),
        CommandHandler("deleteme",      cmd_delete_me),
        CallbackQueryHandler(button_handler),
    ]

    return ConversationHandler(
        entry_points=common_entry,
        states={
            STATE_IDLE: common_entry + [
                MessageHandler(filters.Document.ALL, unknown_message),
            ],
            STATE_WAIT_ANALYZE: [
                MessageHandler(filters.Document.ALL, handle_analyze_file),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_SOURCE_EXTRACT: [
                MessageHandler(filters.Document.ALL, handle_extract_file),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_JOIN_1: [
                MessageHandler(filters.Document.ALL, handle_join_file1),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_JOIN_2: [
                MessageHandler(filters.Document.ALL, handle_join_file2),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_BUILD_BIOS: [
                MessageHandler(filters.Document.ALL, handle_build_bios),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_BUILD_ME: [
                MessageHandler(filters.Document.ALL, handle_build_me),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_DMI_SOURCE: [
                MessageHandler(filters.Document.ALL, handle_dmi_source),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_DMI_TARGET: [
                MessageHandler(filters.Document.ALL, handle_dmi_target),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_WKEY_SOURCE: [
                MessageHandler(filters.Document.ALL, handle_wkey_source),
                CommandHandler("cancel", cancel),
                CallbackQueryHandler(button_handler),
            ],
            STATE_WAIT_WKEY_TARGET: [
                MessageHandler(filters.Document.ALL, handle_wkey_target),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_ME_UPLOAD: [
                MessageHandler(filters.Document.ALL, handle_me_upload),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_ME_SELECTION: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_me_selection),
                MessageHandler(filters.Document.ALL, handle_me_selection),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_JOIN_ME_SELECTION: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_join_me_selection),
                MessageHandler(filters.Document.ALL, handle_join_me_selection),
                CommandHandler("cancel", cancel),
            ],
            # NEW replace states
            STATE_WAIT_REPLACE_ORIGINAL: [
                MessageHandler(filters.Document.ALL, handle_replace_original),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_REPLACE_BIOS_REGION: [
                MessageHandler(filters.Document.ALL, handle_replace_bios_region),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_REPLACE_ME_SELECTION: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_replace_me_selection),
                MessageHandler(filters.Document.ALL, handle_replace_me_selection),
                CommandHandler("cancel", cancel),
            ],
            # Size check workflow states
            STATE_ASK_SIZE_CHECK: [
                CallbackQueryHandler(button_handler),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_LARGE_FILE_1: [
                MessageHandler(filters.Document.ALL, handle_large_file_1),
                CommandHandler("cancel", cancel),
            ],
            STATE_WAIT_LARGE_FILE_2: [
                MessageHandler(filters.Document.ALL, handle_large_file_2),
                CommandHandler("cancel", cancel),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("start",  start),
            MessageHandler(filters.ALL, unknown_message),
        ],
        allow_reentry=True,
    )


# ════════════════════════════════════════════════════════════
#  MAIN
# ════════════════════════════════════════════════════════════

def main():
    print(f"🤖 CSME Toolkit Bot {BOT_VERSION} starting...")
    print(f"📁 Temp folder:   {TEMP_PATH}")
    print(f"📁 ME Repo:       {ME_REPO_PATH}")
    print(f"📁 FIT Repo:      {FIT_REPO_PATH}")
    print(f"🔧 MEAnalyzer:    {MEA_PATH}")
    print(f"👤 Admin ID:      {ADMIN_CHAT_ID}")
    print("─" * 40)

    os.makedirs(TEMP_PATH,    exist_ok=True)
    os.makedirs(ME_REPO_PATH, exist_ok=True)

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(build_conversation())

    print("✅ Bot is running! Press Ctrl+C to stop.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
