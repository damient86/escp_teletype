# ESC/P Teletype

<img src="interface.png">

A simple Python GUI program that lets you use a dot-matrix printer like a receiving teletype.
Instead of sending page formatted print jobs, it prints and feeds one line at a time.

It is capable of receiving and printing:
- RSS/Atom feeds
- JSON -- either URLs or local files
- JSON post requests sent to a locally running HTTP server

This allows the printer to spool dynamically updated data.

## How it works

- **Printer connection**  
  `CR+LF` (carriage return + line feed) moves the paper up one line and returns the print head to the left.  
  -- *Adherance to this behaviour can depend on specific printer settings.*  
  Optional codes can turn **bold**, **underline**, or **condensed** on and off.  

- **Init (ESC @)**  
  This is a “soft reset” command that clears any strange modes the printer might be stuck in. It isn’t needed for normal operation, but can be used to clear are any odd formatting issues.

- **Form Feed (FF)**  
  Sends the printer a full page eject. You normally won’t need this when in teleprinter mode, but it’s available if you want to advance the paper quickly.

- **Feed ingest**  
  The app can watch an RSS/Atom feed or a *JSON file. Every new item is sent to the printer as a line of text that will be printed immediately. **See JSON behaviour*

- **HTTP ingest**  
  A small webserver on the local machine that can accept JSON from other programs

  Example curl via (PowerShell):  
  ```powershell
  Invoke-RestMethod -Method Post `
    -Uri "http://127.0.0.1:8787/line" `
    -ContentType "application/json" `
    -Body '{"text":"Your text here"}'
  ```

- **Log window**  
  Shows you a running log of what was printed, what came in from feeds, and any errors.

## JSON Behaviour

The JSON scraper can be used for URLs or local files.

Local paths:  
Windows: `file:///C:/path/to/file.json`  
Unix-Like: `file:///oath/to/file.json`

The default behaiour of the scraper is as follows:
- The JSON scraper will initially print the entire contents of a file, it will then recheck for changes at the interval setting.  
- If changes are found the program will print *only* the lines with changes
- If the contents of a line are reverted to a state they have had previously they will not be printed.


## Prerequisites

- **Python 3.9+**  
- **PySide6**  -- QUI Toolkit
- **pywin32** (Windows only) -- Needed to communicate with Windows print spooler in RAW mode.  
  *On macOS/Linux, the program uses the inbuilt system `lp` command instead, so pywin32 isn’t required.*
- **feedparser** -- Used to read RSS or Atom feeds.
- **Flask** -- Provides the simple built-in HTTP server for “HTTP ingest.”  .


## Setting up your printer in Windows

To make this work reliably with a dot-matrix printer in modern Windows:

1. **Add the printer** in Windows as a **Generic / Text Only** printer.  
   - Control Panel → Devices and Printers → Add Printer.  
   - When asked for a driver, choose **Generic → Generic / Text Only**.  
   - Point it at your printer, if using a USB-to-parallel adapter often something like **USB001**.

2. **Disable advanced printing features.**  
   - Right-click the printer → Printer Properties → **Advanced** tab.  
   - Uncheck **Enable advanced printing features**.

3. **Enable direct printing.**  
   - In the same **Advanced** tab, select **Print directly to the printer**.  
   - This bypasses Windows’ spooling system and feeds lines out instantly.

4. **Set the print processor to RAW.**  
   - Printer Properties → Advanced → **Print Processor…**  
   - Choose **WinPrint** as the processor and **RAW** as the data type.  
   - This ensures the ESC/P control codes go straight through untouched.

5. **(Optional) Disable bidirectional support.**  
   - Printer Properties → Ports tab.  
   - If you see “Enable bidirectional support,” untick it.  
   - Many USB-to-parallel cables don’t support real status feedback and can hang if it’s enabled.

## Typical install (virtual environment)

On Windows (with a USB-to-parallel printer cable and Generic/Text Only driver installed):

```powershell
python -m venv venv
.\venv\Scripts\activate
pip install PySide6 pywin32 feedparser flask
python escp_teletype.py
```

On macOS/Linux:

```bash
python3 -m venv venv
source venv/bin/activate
pip install PySide6 feedparser flask
python3 escp_teletype.py
```