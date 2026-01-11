#!/usr/bin/env python3
"""
Sortly Sync CLI

Main command-line interface for managing inventory synchronization.

Commands:
    sync        Run inventory sync
    status      Show current status
    dashboard   Open live dashboard
    history     Show sync history
    stores      Show per-store status
    logs        View sync logs
    test        Test configuration
    init        Initialize configuration
"""

import asyncio
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich import box

from config import load_config, create_sample_config
from status import StatusTracker
from dashboard import run_dashboard, print_status_summary

console = Console()


def cmd_sync(args):
    """Run inventory sync."""
    from sync import run_sync
    
    console.print("[bold]Starting inventory sync...[/]\n")
    
    tracker = StatusTracker()
    
    try:
        stats = asyncio.run(run_sync(
            config_path=Path(args.config),
            stores=args.store,
            dry_run=args.dry_run,
            tracker=tracker
        ))
        
        # Display results
        if stats["success"]:
            console.print("\n[bold green]✓ Sync completed successfully[/]")
        else:
            console.print("\n[bold red]✗ Sync completed with errors[/]")
        
        console.print(f"  Stores: {stats['totals']['stores_processed']}")
        console.print(f"  Items updated: {stats['totals']['items_updated']}")
        console.print(f"  Items failed: {stats['totals']['items_failed']}")
        console.print(f"  Duration: {stats['duration_seconds']:.1f}s")
        
        return 0 if stats["success"] else 1
        
    except Exception as e:
        console.print(f"\n[bold red]✗ Sync failed: {e}[/]")
        return 1


def cmd_status(args):
    """Show current status."""
    tracker = StatusTracker()
    
    if args.json:
        current = tracker.get_current_run()
        last = tracker.get_last_run()
        stats = tracker.get_stats(days=7)
        
        output = {
            "current_run": {
                "running": current is not None,
                "started_at": current.started_at.isoformat() if current else None,
                "progress": f"{current.stores_completed}/{current.stores_total}" if current else None
            } if current else None,
            "last_run": {
                "status": last.status,
                "completed_at": last.completed_at.isoformat() if last and last.completed_at else None,
                "items_updated": last.items_updated,
                "duration_seconds": last.duration_seconds
            } if last else None,
            "stats_7d": stats
        }
        
        print(json.dumps(output, indent=2))
    else:
        print_status_summary(tracker)
    
    return 0


def cmd_dashboard(args):
    """Open live dashboard."""
    run_dashboard(watch=args.watch)
    return 0


def cmd_history(args):
    """Show sync history."""
    tracker = StatusTracker()
    history = tracker.get_run_history(limit=args.limit)
    
    if args.json:
        output = [{
            "id": run.id,
            "started_at": run.started_at.isoformat(),
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            "status": run.status,
            "stores": f"{run.stores_completed}/{run.stores_total}",
            "items_updated": run.items_updated,
            "items_failed": run.items_failed,
            "duration_seconds": run.duration_seconds
        } for run in history]
        print(json.dumps(output, indent=2))
    else:
        table = Table(title="Sync History", box=box.ROUNDED)
        table.add_column("ID", style="dim")
        table.add_column("Started")
        table.add_column("Status")
        table.add_column("Stores")
        table.add_column("Updated")
        table.add_column("Failed")
        table.add_column("Duration")
        
        for run in history:
            status_style = {
                "success": "green",
                "failed": "red",
                "running": "yellow",
                "partial": "yellow"
            }.get(run.status, "white")
            
            table.add_row(
                str(run.id),
                run.started_at.strftime("%Y-%m-%d %H:%M"),
                f"[{status_style}]{run.status}[/]",
                f"{run.stores_completed}/{run.stores_total}",
                str(run.items_updated),
                str(run.items_failed) if run.items_failed else "-",
                f"{run.duration_seconds:.0f}s" if run.duration_seconds else "-"
            )
        
        console.print(table)
    
    return 0


def cmd_stores(args):
    """Show per-store status."""
    tracker = StatusTracker()
    stores = tracker.get_all_store_status()
    
    if args.json:
        output = [{
            "key": s.store_key,
            "name": s.store_name,
            "last_sync": s.last_sync_at.isoformat() if s.last_sync_at else None,
            "status": s.last_status,
            "items": s.items_in_sortly,
            "updated_last": s.items_updated_last,
            "failed_last": s.items_failed_last,
            "consecutive_failures": s.consecutive_failures,
            "error": s.error_message
        } for s in stores]
        print(json.dumps(output, indent=2))
    else:
        table = Table(title="Store Status", box=box.ROUNDED)
        table.add_column("Store")
        table.add_column("Status")
        table.add_column("Last Sync")
        table.add_column("Items")
        table.add_column("Updated")
        table.add_column("Failed")
        table.add_column("Alerts")
        
        for store in stores:
            status_style = {
                "success": "green",
                "failed": "red"
            }.get(store.last_status, "dim")
            
            status = f"[{status_style}]{store.last_status or '-'}[/]"
            
            last_sync = store.last_sync_at.strftime("%m-%d %H:%M") if store.last_sync_at else "-"
            
            alert = ""
            if store.consecutive_failures >= 3:
                alert = "[red]⚠ CRITICAL[/]"
            elif store.consecutive_failures >= 1:
                alert = f"[yellow]{store.consecutive_failures} failures[/]"
            
            table.add_row(
                store.store_name,
                status,
                last_sync,
                str(store.items_in_sortly),
                str(store.items_updated_last),
                str(store.items_failed_last) if store.items_failed_last else "-",
                alert
            )
        
        console.print(table)
        
        # Show problems
        problems = [s for s in stores if s.consecutive_failures > 0]
        if problems:
            console.print(f"\n[yellow]⚠ {len(problems)} store(s) need attention[/]")
    
    return 0


def cmd_logs(args):
    """View sync logs."""
    logs_dir = Path("logs")
    
    if not logs_dir.exists():
        console.print("[dim]No logs found[/]")
        return 0
    
    log_files = sorted(logs_dir.glob("sync_*.json"), reverse=True)
    
    if args.last:
        # Show last N logs
        for log_file in log_files[:args.last]:
            console.print(f"\n[bold]{log_file.name}[/]")
            data = json.loads(log_file.read_text())
            console.print(json.dumps(data, indent=2))
    else:
        # List available logs
        table = Table(title="Available Logs", box=box.SIMPLE)
        table.add_column("File")
        table.add_column("Date")
        table.add_column("Status")
        table.add_column("Updated")
        
        for log_file in log_files[:20]:
            try:
                data = json.loads(log_file.read_text())
                status = "[green]success[/]" if data.get("success") else "[red]failed[/]"
                updated = str(data.get("totals", {}).get("items_updated", "-"))
                date = data.get("started_at", "")[:16]
            except:
                status = "[dim]?[/]"
                updated = "-"
                date = "-"
            
            table.add_row(log_file.name, date, status, updated)
        
        console.print(table)
        console.print(f"\n[dim]Use --last N to view log contents[/]")
    
    return 0


def cmd_test(args):
    """Test configuration and connections."""
    console.print("[bold]Testing configuration...[/]\n")
    
    # Test config loading
    try:
        config = load_config(Path(args.config))
        console.print("[green]✓[/] Config file loaded")
        console.print(f"  Stores configured: {len(config.get('stores', {}))}")
    except Exception as e:
        console.print(f"[red]✗[/] Config error: {e}")
        return 1
    
    # Test Sortly connection
    console.print("\n[dim]Testing Sortly API...[/]")
    try:
        from sortly import SortlyClient
        
        async def test_sortly():
            async with SortlyClient(config["sortly"]["api_token"]) as client:
                folders = await client.get_all_folders()
                return len(folders)
        
        folder_count = asyncio.run(test_sortly())
        console.print(f"[green]✓[/] Sortly connected - {folder_count} folders found")
    except Exception as e:
        console.print(f"[red]✗[/] Sortly error: {e}")
        return 1
    
    # Test database connection
    console.print("\n[dim]Testing database connection...[/]")
    try:
        import pyodbc
        conn_str = (
            f"DRIVER={{ODBC Driver 18 for SQL Server}};"
            f"SERVER={config.get('database', {}).get('server', 'localhost')};"
            f"DATABASE=master;"
            f"UID={config.get('database', {}).get('username', 'sa')};"
            f"PWD={config.get('database', {}).get('password', '')};"
            f"TrustServerCertificate=yes;"
        )
        conn = pyodbc.connect(conn_str)
        conn.close()
        console.print("[green]✓[/] SQL Server connected")
    except Exception as e:
        console.print(f"[red]✗[/] Database error: {e}")
        return 1
    
    # Check MDF files
    console.print("\n[dim]Checking database files...[/]")
    db_path = Path(config.get("database_path", ""))
    found = 0
    missing = 0
    
    for store_key, store_config in config.get("stores", {}).items():
        mdf_file = db_path / store_config.get("database_file", "")
        if mdf_file.exists():
            found += 1
        else:
            missing += 1
            console.print(f"  [yellow]Missing:[/] {store_config.get('database_file')}")
    
    if missing == 0:
        console.print(f"[green]✓[/] All {found} database files found")
    else:
        console.print(f"[yellow]![/] {found} found, {missing} missing")
    
    console.print("\n[bold green]Configuration test complete![/]")
    return 0


def cmd_init(args):
    """Initialize configuration."""
    config_path = Path(args.output)
    
    if config_path.exists() and not args.force:
        console.print(f"[yellow]Config already exists: {config_path}[/]")
        console.print("Use --force to overwrite")
        return 1
    
    create_sample_config(config_path)
    console.print(f"\n[green]✓[/] Created {config_path}")
    console.print("\nNext steps:")
    console.print("1. Get your Sortly folder IDs:")
    console.print(f"   [dim]python map_folders.py --token YOUR_TOKEN --format tree[/]")
    console.print("2. Update store configurations with folder IDs")
    console.print("3. Set environment variables:")
    console.print("   [dim]export SORTLY_API_TOKEN=your_token[/]")
    console.print("   [dim]export DB_PASSWORD=your_password[/]")
    console.print("4. Test configuration:")
    console.print(f"   [dim]python cli.py test --config {config_path}[/]")
    
    return 0


def cmd_analyze(args):
    """Analyze ROWriter database structure."""
    from analyze_rowriter import analyze_rowriter
    from config import load_config, get_config_path, get_data_path
    
    # Determine which .bak file to analyze
    bak_path = None
    
    if args.bak_file:
        # Direct path provided
        bak_path = Path(args.bak_file)
    else:
        # Load config and find a store
        try:
            config = load_config(get_config_path())
            stores = config.get("stores", {})
            
            if args.store:
                # Specific store requested
                if args.store not in stores:
                    console.print(f"[red]Store not found: {args.store}[/]")
                    console.print(f"Available: {', '.join(stores.keys())}")
                    return 1
                store_config = stores[args.store]
            else:
                # Use first store
                if not stores:
                    console.print("[red]No stores configured. Provide a .bak file path.[/]")
                    return 1
                store_key = list(stores.keys())[0]
                store_config = stores[store_key]
                console.print(f"[dim]Using first configured store: {store_key}[/]\n")
            
            # Build path
            database_path = Path(config.get("database_path", get_data_path() / "bak"))
            bak_path = database_path / store_config["database_file"]
            
        except Exception as e:
            console.print(f"[red]Error loading config: {e}[/]")
            console.print("Provide a .bak file path directly: python cli.py analyze /path/to/file.bak")
            return 1
    
    if not bak_path.exists():
        console.print(f"[red]File not found: {bak_path}[/]")
        return 1
    
    console.print(f"[bold]Analyzing: {bak_path}[/]\n")
    
    try:
        asyncio.run(analyze_rowriter(str(bak_path), args.output))
        return 0
    except Exception as e:
        console.print(f"[red]Analysis failed: {e}[/]")
        return 1


def main():
    parser = argparse.ArgumentParser(
        description="Sortly Inventory Sync",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s sync                    Run full sync
  %(prog)s sync --store marlboro   Sync single store
  %(prog)s sync --dry-run          Preview without updating
  %(prog)s status                  Show current status
  %(prog)s dashboard --watch       Live dashboard
  %(prog)s stores                  Per-store status
  %(prog)s test                    Test configuration
        """
    )
    
    parser.add_argument("--config", "-c", default="config.json", help="Config file")
    
    subparsers = parser.add_subparsers(dest="command", help="Command to run")
    
    # sync command
    sync_parser = subparsers.add_parser("sync", help="Run inventory sync")
    sync_parser.add_argument("--store", "-s", action="append", help="Sync specific store(s)")
    sync_parser.add_argument("--dry-run", "-n", action="store_true", help="Preview only")
    sync_parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    
    # status command
    status_parser = subparsers.add_parser("status", help="Show current status")
    status_parser.add_argument("--json", "-j", action="store_true", help="JSON output")
    
    # dashboard command
    dash_parser = subparsers.add_parser("dashboard", help="Open live dashboard")
    dash_parser.add_argument("--watch", "-w", action="store_true", help="Live updates")
    
    # history command
    hist_parser = subparsers.add_parser("history", help="Show sync history")
    hist_parser.add_argument("--limit", "-n", type=int, default=20, help="Number of entries")
    hist_parser.add_argument("--json", "-j", action="store_true", help="JSON output")
    
    # stores command
    stores_parser = subparsers.add_parser("stores", help="Show per-store status")
    stores_parser.add_argument("--json", "-j", action="store_true", help="JSON output")
    
    # logs command
    logs_parser = subparsers.add_parser("logs", help="View sync logs")
    logs_parser.add_argument("--last", "-l", type=int, help="Show last N log contents")
    
    # test command
    test_parser = subparsers.add_parser("test", help="Test configuration")
    
    # init command
    init_parser = subparsers.add_parser("init", help="Initialize configuration")
    init_parser.add_argument("--output", "-o", default="config.json", help="Output file")
    init_parser.add_argument("--force", "-f", action="store_true", help="Overwrite existing")
    
    # analyze command
    analyze_parser = subparsers.add_parser("analyze", help="Analyze ROWriter database structure")
    analyze_parser.add_argument("bak_file", nargs="?", help="Path to .bak file (or uses first configured store)")
    analyze_parser.add_argument("--output", "-o", help="Save JSON report to file")
    analyze_parser.add_argument("--store", "-s", help="Analyze specific store by name")
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        return 0
    
    commands = {
        "sync": cmd_sync,
        "status": cmd_status,
        "dashboard": cmd_dashboard,
        "history": cmd_history,
        "stores": cmd_stores,
        "logs": cmd_logs,
        "test": cmd_test,
        "init": cmd_init,
        "analyze": cmd_analyze,
    }
    
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
