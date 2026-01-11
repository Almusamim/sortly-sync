# Windows Setup Guide

This guide is for running Sortly Sync on Windows **without Docker**.

## Prerequisites

1. **Python 3.11+** - Download from [python.org](https://www.python.org/downloads/)
2. **SQL Server** - You likely already have this since ROWriter uses it
3. **ODBC Driver 18** - Download from [Microsoft](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server)

## Installation

### 1. Download and Extract

Extract the sortly-sync folder to `C:\sortly-sync` (or wherever you prefer).

### 2. Install Python Dependencies

Open PowerShell as Administrator:

```powershell
cd C:\sortly-sync
pip install -r requirements.txt
```

### 3. Setup Configuration

```powershell
# Create directories and copy templates
.\run.bat setup

# Edit configuration files
notepad config\.env
notepad config\config.json
```

### 4. Place MDF Files

Either:
- Copy your `.mdf` files to `C:\sortly-sync\data\mdf\`
- Or update `database_path` in config.json to point to where they already are

### 5. Test

```powershell
.\run.bat test
```

## Running

### Manual Run

```powershell
.\run.bat sync
```

### View Status

```powershell
.\run.bat status
.\run.bat dashboard
```

## Scheduling with Task Scheduler

### Create Scheduled Task

1. Open **Task Scheduler** (search in Start menu)

2. Click **Create Task** (not Basic Task)

3. **General tab:**
   - Name: `Sortly Inventory Sync`
   - Run whether user is logged on or not: ✓
   - Run with highest privileges: ✓

4. **Triggers tab:**
   - New → Daily → 2:00 AM
   - Enabled: ✓

5. **Actions tab:**
   - New → Start a program
   - Program: `C:\sortly-sync\run.bat`
   - Arguments: `sync`
   - Start in: `C:\sortly-sync`

6. **Settings tab:**
   - Allow task to be run on demand: ✓
   - If the task fails, restart every: 5 minutes
   - Stop the task if it runs longer than: 3 hours

7. Click **OK** and enter your Windows password

### Verify Task

```powershell
# List scheduled tasks
schtasks /query /tn "Sortly Inventory Sync"

# Run task manually
schtasks /run /tn "Sortly Inventory Sync"

# View task history
# Open Task Scheduler → Find task → History tab
```

## Alternative: Windows Service

For even more reliability, you can run as a Windows Service using NSSM:

1. Download [NSSM](https://nssm.cc/download)

2. Install as service:
```powershell
nssm install SortlySync "C:\Python312\python.exe" "C:\sortly-sync\app\scheduler.py"
nssm set SortlySync AppDirectory "C:\sortly-sync"
nssm set SortlySync AppEnvironmentExtra "CONFIG_PATH=C:\sortly-sync\config\config.json"
```

3. Start service:
```powershell
nssm start SortlySync
```

## Troubleshooting

### Python not found

Add Python to PATH:
```powershell
$env:PATH += ";C:\Python312;C:\Python312\Scripts"
```

### ODBC Driver errors

1. Verify driver is installed:
```powershell
odbcad32
# Check "Drivers" tab for "ODBC Driver 18 for SQL Server"
```

2. If missing, download from Microsoft

### Permission errors

Run PowerShell as Administrator

### Database connection fails

Check SQL Server is running:
```powershell
Get-Service MSSQLSERVER
```

## Logs

Logs are stored in:
- `C:\sortly-sync\logs\sync.log` - Main log
- `C:\sortly-sync\logs\runs\` - Per-run JSON logs

View recent logs:
```powershell
Get-Content .\logs\sync.log -Tail 50
```
