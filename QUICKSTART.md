# Quick Start Guide

Get Sortly Sync running in 10 minutes.

## Prerequisites

- A Linux server (Ubuntu 24.04 LTS recommended) OR Windows with Docker Desktop
- Docker and Docker Compose installed
- Your Sortly API token
- Access to your ROWriter .bak database files

## Step 1: Download and Extract

```bash
# Extract to your preferred location
unzip sortly-sync.zip -d /opt/
cd /opt/sortly-sync
```

## Step 2: Configure Credentials

```bash
# Copy the sample environment file
cp config/.env.sample config/.env

# Edit with your credentials
nano config/.env
```

Add your credentials:
```
SORTLY_API_TOKEN=your_sortly_api_token_here
DB_PASSWORD=YourStrong!Pass123
```

## Step 3: Get Your Sortly Folder IDs

```bash
# Start the containers
docker-compose up -d

# Wait for SQL Server to start (about 30 seconds)
sleep 30

# Map your Sortly folders
docker-compose exec app python map_folders.py --format tree
```

You'll see output like:
```
📁 All Items
├── 📁 Central Jersey (ID: 1001)
│   ├── 📁 Marlboro Store (ID: 1002)
│   ├── 📁 Freehold (ID: 1003)
```

## Step 4: Configure Stores

```bash
# Copy the sample config
cp config/config.sample.json config/config.json

# Edit with your store mappings
nano config/config.json
```

Update each store with:
- The actual .bak filename
- The Sortly folder ID from step 3

Example:
```json
{
  "stores": {
    "marlboro": {
      "database_file": "Marlboro_Data.bak",
      "sortly_folder_id": 1002,
      "sortly_folder_name": "Marlboro Store"
    }
  }
}
```

## Step 5: Add Your Database Files

Copy your ROWriter .bak files:
```bash
cp /path/to/your/mdf/files/*.bak data/bak/
```

## Step 6: Test

```bash
# Test the configuration
docker-compose exec app python cli.py test

# Run a dry-run (no changes made)
docker-compose exec app python cli.py sync --dry-run
```

## Step 7: Run First Sync

```bash
# Run actual sync
docker-compose exec app python cli.py sync

# Watch the dashboard
docker-compose exec app python cli.py dashboard --watch
```

## Step 8: Enable Automatic Scheduling

The scheduler is already running! It will sync at 2 AM every day.

Check the schedule:
```bash
docker-compose logs scheduler
```

## Done! 🎉

Your inventory will now sync automatically every night.

## Common Commands

```bash
# Check status
docker-compose exec app python cli.py status

# Manual sync
docker-compose exec app python cli.py sync

# View logs
docker-compose logs -f

# Restart services
docker-compose restart

# Stop everything
docker-compose down
```

## Next Steps

- Read the full [README.md](README.md) for detailed documentation
- Set up [Slack alerts](docs/alerts.md) for notifications
- Review [troubleshooting guide](docs/troubleshooting.md) if you have issues
