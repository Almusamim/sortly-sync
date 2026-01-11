#!/usr/bin/env python3
"""
Health Check Daemon

Monitors sync status and sends alerts if:
- No successful sync in 26 hours
- Multiple consecutive store failures
- Database connectivity issues
"""

import asyncio
import logging
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from rich.console import Console

from config import load_config, get_config_path, get_data_path
from status import StatusTracker
from alerts import send_alert

console = Console()
log = logging.getLogger(__name__)


class HealthChecker:
    """Health monitoring for Sortly Sync."""
    
    def __init__(self, config_path: Path = Path("config.json")):
        self.config = load_config(config_path)
        self.tracker = StatusTracker()
        self.last_alert_time: dict[str, datetime] = {}
        
        # Alert cooldown to avoid spam (1 hour between same alerts)
        self.alert_cooldown = timedelta(hours=1)
    
    def check_all(self) -> dict:
        """Run all health checks."""
        issues = []
        
        # Check 1: Recent successful sync
        last_run = self.tracker.get_last_run()
        if last_run:
            time_since = datetime.now() - (last_run.completed_at or last_run.started_at)
            
            if time_since > timedelta(hours=26):
                issues.append({
                    "level": "critical",
                    "check": "last_sync",
                    "message": f"No successful sync in {time_since.total_seconds() / 3600:.1f} hours"
                })
            elif time_since > timedelta(hours=25):
                issues.append({
                    "level": "warning",
                    "check": "last_sync",
                    "message": f"Sync due soon - last sync {time_since.total_seconds() / 3600:.1f} hours ago"
                })
            
            if last_run.status == "failed":
                issues.append({
                    "level": "error",
                    "check": "last_status",
                    "message": f"Last sync failed: {last_run.error_message or 'Unknown error'}"
                })
        else:
            issues.append({
                "level": "warning",
                "check": "no_history",
                "message": "No sync history found - has sync ever run?"
            })
        
        # Check 2: Store health
        stores = self.tracker.get_all_store_status()
        critical_stores = [s for s in stores if s.consecutive_failures >= 3]
        warning_stores = [s for s in stores if 1 <= s.consecutive_failures < 3]
        
        if critical_stores:
            issues.append({
                "level": "critical",
                "check": "store_failures",
                "message": f"{len(critical_stores)} store(s) with 3+ consecutive failures: {', '.join(s.store_name for s in critical_stores)}"
            })
        
        if warning_stores:
            issues.append({
                "level": "warning",
                "check": "store_failures",
                "message": f"{len(warning_stores)} store(s) with recent failures"
            })
        
        # Check 3: Currently running check (stuck?)
        current = self.tracker.get_current_run()
        if current:
            runtime = datetime.now() - current.started_at
            if runtime > timedelta(hours=3):
                issues.append({
                    "level": "critical",
                    "check": "stuck_sync",
                    "message": f"Sync appears stuck - running for {runtime.total_seconds() / 3600:.1f} hours"
                })
        
        return {
            "healthy": len([i for i in issues if i["level"] == "critical"]) == 0,
            "issues": issues,
            "checked_at": datetime.now().isoformat()
        }
    
    async def maybe_send_alert(self, issue: dict) -> None:
        """Send alert if not in cooldown period."""
        key = f"{issue['check']}_{issue['level']}"
        
        if key in self.last_alert_time:
            if datetime.now() - self.last_alert_time[key] < self.alert_cooldown:
                return  # Still in cooldown
        
        # Send alert
        emoji = {
            "critical": "🚨",
            "error": "❌",
            "warning": "⚠️"
        }.get(issue["level"], "ℹ️")
        
        await send_alert(
            self.config.get("alerts", {}),
            subject=f"{emoji} Sortly Sync Health Alert",
            message=f"[{issue['level'].upper()}] {issue['message']}"
        )
        
        self.last_alert_time[key] = datetime.now()
    
    async def run_daemon(self, interval: int = 300):
        """Run continuous health monitoring."""
        log.info(f"Starting health check daemon (interval: {interval}s)")
        
        while True:
            try:
                result = self.check_all()
                
                # Log status
                if result["healthy"]:
                    log.info("Health check passed")
                else:
                    log.warning(f"Health check found {len(result['issues'])} issues")
                
                # Send alerts for critical/error issues
                for issue in result["issues"]:
                    if issue["level"] in ("critical", "error"):
                        await self.maybe_send_alert(issue)
                
            except Exception as e:
                log.exception(f"Health check error: {e}")
            
            await asyncio.sleep(interval)


def print_health_status():
    """Print current health status."""
    checker = HealthChecker()
    result = checker.check_all()
    
    if result["healthy"]:
        console.print("[bold green]✓ System healthy[/]")
    else:
        console.print("[bold red]✗ Issues detected[/]")
    
    console.print()
    
    for issue in result["issues"]:
        style = {
            "critical": "bold red",
            "error": "red",
            "warning": "yellow"
        }.get(issue["level"], "white")
        
        console.print(f"[{style}][{issue['level'].upper()}][/] {issue['message']}")
    
    if not result["issues"]:
        console.print("[dim]No issues found[/]")
    
    return 0 if result["healthy"] else 1


async def run_daemon():
    """Run health daemon."""
    checker = HealthChecker()
    await checker.run_daemon()


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Health Check")
    parser.add_argument("--daemon", "-d", action="store_true", help="Run as daemon")
    parser.add_argument("--interval", "-i", type=int, default=300, help="Check interval (seconds)")
    parser.add_argument("--json", "-j", action="store_true", help="JSON output")
    
    args = parser.parse_args()
    
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s"
    )
    
    if args.daemon:
        asyncio.run(run_daemon())
    elif args.json:
        import json
        checker = HealthChecker()
        result = checker.check_all()
        print(json.dumps(result, indent=2))
        sys.exit(0 if result["healthy"] else 1)
    else:
        sys.exit(print_health_status())


if __name__ == "__main__":
    main()
