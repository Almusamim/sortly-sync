#!/usr/bin/env python3
"""
Scheduler - Runs sync on a cron-like schedule.

Runs inside Docker, handles timezone, and ensures sync runs even if
container was restarted.
"""

import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

from croniter import croniter

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.environ.get("LOG_PATH", "logs") + "/scheduler.log")
    ]
)
log = logging.getLogger(__name__)


class Scheduler:
    """Cron-like scheduler for running sync jobs."""
    
    def __init__(self):
        self.schedule = os.environ.get("SYNC_SCHEDULE", "0 2 * * *")  # Default: 2 AM daily
        self.config_path = Path(os.environ.get("CONFIG_PATH", "config/config.json"))
        self.last_run_file = Path(os.environ.get("DATA_PATH", "data")) / ".last_scheduled_run"
    
    def get_next_run(self) -> datetime:
        """Calculate next run time based on cron expression."""
        cron = croniter(self.schedule, datetime.now())
        return cron.get_next(datetime)
    
    def should_run_immediately(self) -> bool:
        """Check if we missed a scheduled run (e.g., container was down)."""
        if not self.last_run_file.exists():
            return False
        
        try:
            last_run = datetime.fromisoformat(self.last_run_file.read_text().strip())
            
            # Check if we missed a run
            cron = croniter(self.schedule, last_run)
            next_scheduled = cron.get_next(datetime)
            
            # If next scheduled time is in the past, we missed it
            if next_scheduled < datetime.now():
                log.info(f"Missed scheduled run at {next_scheduled}, running now")
                return True
                
        except Exception as e:
            log.warning(f"Could not check last run: {e}")
        
        return False
    
    def record_run(self):
        """Record that a run completed."""
        self.last_run_file.parent.mkdir(parents=True, exist_ok=True)
        self.last_run_file.write_text(datetime.now().isoformat())
    
    async def run_sync(self):
        """Execute the sync."""
        log.info("Starting scheduled sync...")
        
        try:
            # Import here to avoid circular imports
            from sync import run_sync
            from status import StatusTracker
            
            tracker = StatusTracker(
                db_path=Path(os.environ.get("DATA_PATH", "data")) / "status.db"
            )
            
            stats = await run_sync(
                config_path=self.config_path,
                tracker=tracker
            )
            
            self.record_run()
            
            if stats["success"]:
                log.info(f"Sync completed successfully: {stats['totals']['items_updated']} items updated")
            else:
                log.error(f"Sync completed with errors: {stats['errors']}")
                
        except Exception as e:
            log.exception(f"Sync failed: {e}")
    
    async def run(self):
        """Main scheduler loop."""
        log.info(f"Scheduler started with schedule: {self.schedule}")
        log.info(f"Config: {self.config_path}")
        
        # Check if we missed a run
        if self.should_run_immediately():
            await self.run_sync()
        
        while True:
            next_run = self.get_next_run()
            wait_seconds = (next_run - datetime.now()).total_seconds()
            
            log.info(f"Next sync scheduled for {next_run} ({wait_seconds/3600:.1f} hours)")
            
            # Wait until next run (check every minute for shutdown)
            while datetime.now() < next_run:
                await asyncio.sleep(60)
            
            # Run sync
            await self.run_sync()


async def main():
    scheduler = Scheduler()
    await scheduler.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Scheduler stopped")
