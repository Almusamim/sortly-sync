# Troubleshooting Guide

Common issues and their solutions.

## Table of Contents

- [Quick Diagnosis](#quick-diagnosis)
- [Connection Issues](#connection-issues)
- [Database Issues](#database-issues)
- [Sortly API Issues](#sortly-api-issues)
- [Docker Issues](#docker-issues)
- [Performance Issues](#performance-issues)

---

## Quick Diagnosis

Run these commands first to identify the problem:

```bash
# Check overall system health
docker-compose exec app python healthcheck.py

# Check service status
docker-compose ps

# View recent logs
docker-compose logs --tail=50
```

---

## Connection Issues

### "Cannot connect to SQL Server"

**Symptoms:**
- `Connection refused` error
- `Login failed` error

**Solutions:**

1. **Check SQL Server is running:**
   ```bash
   docker-compose ps sqlserver
   docker-compose logs sqlserver
   ```

2. **Wait for SQL Server to fully start** (takes 30-60 seconds):
   ```bash
   # Watch the logs until you see "SQL Server is now ready"
   docker-compose logs -f sqlserver
   ```

3. **Verify password:**
   ```bash
   # Check your .env file
   cat config/.env | grep DB_PASSWORD
   ```
   
   Password requirements:
   - At least 8 characters
   - Contains uppercase, lowercase, numbers
   - Contains special character

4. **Test connection manually:**
   ```bash
   docker-compose exec sqlserver /opt/mssql-tools18/bin/sqlcmd \
     -S localhost -U sa -P 'YourPassword' -C -Q "SELECT 1"
   ```

### "Cannot connect to Sortly API"

**Symptoms:**
- `401 Unauthorized` error
- `Connection timeout` to api.sortly.com

**Solutions:**

1. **Verify API token:**
   ```bash
   # Test token directly
   curl -H "Authorization: Bearer YOUR_TOKEN" \
     https://api.sortly.com/api/v1/folders
   ```

2. **Check token in config:**
   ```bash
   cat config/.env | grep SORTLY_API_TOKEN
   ```

3. **Regenerate token** in Sortly:
   Settings → Public API → Generate New Token

---

## Database Issues

### "Database file not found"

**Symptoms:**
- `FileNotFoundError: Database file not found`

**Solutions:**

1. **Check file exists:**
   ```bash
   ls -la data/bak/
   ```

2. **Check filename matches config:**
   ```bash
   # In config.json
   grep "database_file" config/config.json
   
   # Actual files
   ls data/bak/
   ```

3. **Check file permissions:**
   ```bash
   chmod 644 data/bak/*.bak
   ```

### "Cannot attach database"

**Symptoms:**
- `CREATE DATABASE failed`
- `Access denied` error

**Solutions:**

1. **Check MDF file isn't corrupted:**
   ```bash
   file data/bak/YourFile.bak
   # Should show: "Microsoft SQL Server database"
   ```

2. **Ensure file isn't in use elsewhere:**
   - MDF files can only be attached to one SQL Server at a time
   - Check if another process has the file open

3. **Check SQL Server logs:**
   ```bash
   docker-compose logs sqlserver | grep -i error
   ```

### "Table not found" or "Column not found"

**Symptoms:**
- `Invalid object name 'Inventory'`
- `Invalid column name 'PartNumber'`

**Solutions:**

1. **Discover the actual schema:**
   ```bash
   docker-compose exec app python -c "
   from database import ROWriterDB
   import asyncio
   
   async def discover():
       async with ROWriterDB('/app/data/bak/YourFile.bak') as db:
           result = await db.find_inventory_table()
           print(f'Table: {result[0]}')
           print(f'SKU Column: {result[1]}')
           print(f'Qty Column: {result[2]}')
   
   asyncio.run(discover())
   "
   ```

2. **Update config.json** with correct names:
   ```json
   {
     "database": {
       "inventory_table": "ActualTableName",
       "sku_column": "ActualSKUColumn",
       "quantity_column": "ActualQtyColumn"
     }
   }
   ```

---

## Sortly API Issues

### "Rate limit exceeded"

**Symptoms:**
- `429 Too Many Requests` error
- Sync pauses frequently

**Solutions:**

This is usually handled automatically. If it persists:

1. **Check if another process is using the API:**
   - Other integrations
   - Manual API calls

2. **Reduce sync frequency** (if running multiple times per day)

3. **Wait 15 minutes** for rate limit window to reset

### "SKU not matching"

**Symptoms:**
- Items in Sortly not getting updated
- `items_matched: 0` in logs

**Solutions:**

1. **Check where SKU is stored in Sortly:**
   - `sid` field (most common)
   - Custom attribute named "SKU"
   - Custom attribute named "Part Number"

2. **View a sample item:**
   ```bash
   docker-compose exec app python -c "
   from sortly import SortlyClient, extract_sku
   import asyncio
   
   async def check():
       async with SortlyClient('YOUR_TOKEN') as client:
           items = await client.get_items_in_folder(YOUR_FOLDER_ID)
           for item in items[:3]:
               print(f'Name: {item[\"name\"]}')
               print(f'SID: {item.get(\"sid\")}')
               print(f'Extracted SKU: {extract_sku(item)}')
               print()
   
   asyncio.run(check())
   "
   ```

3. **Verify SKUs match between systems:**
   - Check for leading/trailing spaces
   - Check for case sensitivity
   - Check for different formats (ABC-123 vs ABC123)

---

## Docker Issues

### "Container keeps restarting"

**Symptoms:**
- `docker-compose ps` shows "Restarting"
- Services won't stay up

**Solutions:**

1. **Check container logs:**
   ```bash
   docker-compose logs --tail=100 <service_name>
   ```

2. **Check for memory issues:**
   ```bash
   docker stats
   ```
   
   SQL Server needs at least 2GB RAM.

3. **Check disk space:**
   ```bash
   df -h
   ```

### "Permission denied"

**Symptoms:**
- Cannot write to volumes
- Cannot access MDF files

**Solutions:**

1. **Fix directory permissions:**
   ```bash
   sudo chown -R 1000:1000 data/ logs/
   chmod -R 755 data/ logs/
   ```

2. **For MDF files specifically:**
   ```bash
   chmod 644 data/bak/*.bak
   ```

---

## Performance Issues

### "Sync is very slow"

**Symptoms:**
- Sync takes hours instead of minutes
- Frequent rate limit pauses

**Causes & Solutions:**

1. **Too many items changed:**
   - First sync will be slowest
   - Subsequent syncs only update changes

2. **Database queries slow:**
   ```bash
   # Check database performance
   docker-compose logs sqlserver | grep -i "long running"
   ```

3. **Network latency:**
   - Run server geographically closer to Sortly (US-based)

### "High memory usage"

**Solutions:**

1. **Limit SQL Server memory:**
   Add to `docker-compose.yml`:
   ```yaml
   sqlserver:
     environment:
       - MSSQL_MEMORY_LIMIT_MB=2048
   ```

2. **Restart services to free memory:**
   ```bash
   docker-compose restart
   ```

---

## Getting Help

If you can't resolve an issue:

1. **Gather diagnostic info:**
   ```bash
   # System info
   docker-compose exec app python cli.py status --json > status.json
   
   # Recent logs
   docker-compose logs --tail=200 > logs.txt
   
   # Config (remove sensitive data first!)
   cp config/config.json config_sanitized.json
   # Edit to remove passwords/tokens
   ```

2. **Check log files:**
   ```bash
   ls -la logs/
   cat logs/runs/*.json | tail -1 | jq .
   ```

3. **Include in support request:**
   - Error message (exact text)
   - Steps to reproduce
   - status.json output
   - Relevant log excerpts
