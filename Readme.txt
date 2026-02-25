====================================================
 Intel ME Region BIOS Search Telegram Bot
====================================================

A fully automated Telegram BIOS Processing Bot designed to:

- Analyze BIOS firmware
- Detect Intel ME Region Version & SKU
- Extract ME Region
- Match correct ME Cleaned Region
- Replace ME Region automatically
- Process DMI Information
- Inject Windows Keys (WKEY)
- Generate ready-to-flash BIOS

This bot uses ME Analyzer–based detection logic to ensure accurate
ME Region selection from multiple region files based on:

- ME Version
- SKU Type (Consumer / Corporate)
- Firmware Family


====================================================
 FEATURES
====================================================

* Automatic BIOS firmware analysis
* Intel ME Region version detection
* SKU-based ME Region file filtering
* ME Region extraction
* ME Region replacement
* DMI Data processing
* Windows Product Key injection
* Multi-file ME Region repository support
* Automated firmware rebuilding
* Telegram command-based workflow


====================================================
 BOT WORKFLOW
====================================================

User Uploads BIOS File
        |
        V
ME Analyzer Runs
        |
        V
Detect ME Version + SKU
        |
        V
Bot Lists Matching ME Region Files
        |
        V
User Selects Region
        |
        V
ME Region Replaced
        |
        V
DMI + WKEY Injected
        |
        V
Ready BIOS Generated


====================================================
 PROJECT STRUCTURE
====================================================

bios-me-bot/

|-- bot.py
|-- config.py                (NOT INCLUDED – contains API keys)

|-- modules/
|   |-- me_tools.py
|   |-- dmi_tool.py
|   |-- wkey_tool.py

|-- tools/
|   |-- MEAnalyzer.exe
|   |-- FIT.exe

|-- me_regions/
|   |-- ME_11_CONS.bin
|   |-- ME_11_CORP.bin
|   |-- ME_12_CONS.bin
|   |-- ...

|-- output/


====================================================
 REQUIREMENTS
====================================================

Python Version:
Python 3.10 or higher


Required Python Modules:

pip install python-telegram-bot
pip install asyncio
pip install pathlib
pip install shutil
pip install subprocess


====================================================
 EXTERNAL TOOLS REQUIRED
====================================================

You must place the following tools inside the /tools directory:

- MEAnalyzer.exe
- Intel Flash Image Tool (FIT.exe)

These tools are used for:

- ME Firmware Detection
- Region Extraction
- Firmware Rebuilding


====================================================
 TELEGRAM BOT SETUP
====================================================

1. Create bot using @BotFather on Telegram
2. Copy your Bot Token

Create a file named:

config.py

Add:

BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN"

NOTE:
Do NOT upload this file to GitHub.


====================================================
 RUN THE BOT
====================================================

python bot.py


====================================================
 BOT COMMANDS
====================================================

/start  - Start Bot
Upload BIOS  - Begin Processing
Select ME    - Choose Matching ME Region
Process      - Build Cleaned BIOS


====================================================
 NOTES
====================================================

- ME Region files must be stored according to:
  * ME Version
  * SKU Type

- Multiple ME files with same version are supported
- Bot will only display ME Regions matching detected SKU


====================================================
 SECURITY
====================================================

Make sure:

- config.py is added to .gitignore
- Do NOT upload your bot token publicly


Example .gitignore:

config.py
output/
__pycache__/
*.bin
*.rom


====================================================
 FUTURE IMPROVEMENTS
====================================================

- AMD BIOS Support
- Auto ME Cleaning
- Web Panel
- BIOS Vendor Detection
- Batch Processing

====================================================
