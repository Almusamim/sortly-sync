#!/usr/bin/env python3
"""
Terminal UI Dashboard for Sortly Sync.

Shows real-time status, per-store health, and sync history.
"""

import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path

from rich.console import Console, Group
from rich.live import Live
from rich.table import Table
from rich.panel import Panel
from rich.layout import Layout
from rich.text import Text
from rich.style import Style
from rich import box

from status import StatusTracker, SyncRun, StoreStatus
from config import load_config


console = Console()


def create_header() -> Panel:
    """Create dashboard header."""
    grid = Table.grid(expand=True)
    grid.add_column(justify="left")
    grid.add_column(justify="center")
    grid.add_column(justify="right")
    
    grid.add_row(
        "[bold blue]Sortly Inventory Sync[/]",
        "[dim]Dashboard[/]",
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )
    
    return Panel(grid, style="white on blue", height=3)


def create_system_status(tracker: StatusTracker) -> Panel:
    """Create system status panel."""
    current_run = tracker.get_current_run()
    last_run = tracker.get_last_run()
    system = tracker.get_all_system_status()
    
    lines = []
    
    # Current status
    if current_run:
        elapsed = (datetime.now() - current_run.started_at).total_seconds()
        lines.append(f"[bold yellow]● SYNC IN PROGRESS[/]")
        lines.append(f"  Started: {current_run.started_at.strftime('%H:%M:%S')}")
        lines.append(f"  Elapsed: {elapsed:.0f}s")
        lines.append(f"  Progress: {current_run.stores_completed}/{current_run.stores_total} stores")
        lines.append(f"  Updated: {current_run.items_updated} items")
    elif last_run:
        if last_run.status == "success":
            lines.append(f"[bold green]● HEALTHY[/]")
        else:
            lines.append(f"[bold red]● LAST RUN FAILED[/]")
        
        lines.append(f"  Last sync: {last_run.completed_at.strftime('%Y-%m-%d %H:%M')}")
        lines.append(f"  Duration: {last_run.duration_seconds:.0f}s")
        lines.append(f"  Updated: {last_run.items_updated} items")
        
        if last_run.error_message:
            lines.append(f"  [red]Error: {last_run.error_message[:50]}...[/]")
    else:
        lines.append("[dim]● NO SYNC DATA[/]")
        lines.append("  Run your first sync to see status")
    
    # Next scheduled run (if we can detect it)
    lines.append("")
    lines.append("[dim]Next scheduled: 02:00 daily[/]")
    
    return Panel(
        "\n".join(lines),
        title="[bold]System Status[/]",
        border_style="green" if (last_run and last_run.status == "success") else "yellow"
    )


def create_stats_panel(tracker: StatusTracker) -> Panel:
    """Create statistics panel."""
    stats = tracker.get_stats(days=7)
    
    table = Table(show_header=False, box=None, padding=(0, 1))
    table.add_column(style="dim")
    table.add_column(justify="right", style="bold")
    
    table.add_row("Last 7 days", "")
    table.add_row("Total runs", str(stats["total_runs"]))
    table.add_row("Successful", f"[green]{stats['successful_runs']}[/]")
    table.add_row("Failed", f"[red]{stats['failed_runs']}[/]")
    table.add_row("Success rate", f"{stats['success_rate']:.1f}%")
    table.add_row("Items updated", str(stats["total_items_updated"]))
    table.add_row("Avg duration", f"{stats['avg_duration_seconds']:.0f}s")
    
    return Panel(table, title="[bold]Statistics[/]")


def create_store_table(tracker: StatusTracker) -> Panel:
    """Create per-store status table."""
    stores = tracker.get_all_store_status()
    
    table = Table(
        box=box.SIMPLE,
        show_header=True,
        header_style="bold cyan",
        expand=True
    )
    
    table.add_column("Store", style="bold")
    table.add_column("Status", justify="center")
    table.add_column("Last Sync", justify="center")
    table.add_column("Items", justify="right")
    table.add_column("Updated", justify="right")
    table.add_column("Failed", justify="right")
    table.add_column("", justify="center")  # Alert indicator
    
    for store in stores:
        # Status indicator
        if store.last_status == "success":
            status = "[green]✓[/]"
        elif store.last_status == "failed":
            status = "[red]✗[/]"
        elif store.last_status == "running":
            status = "[yellow]●[/]"
        else:
            status = "[dim]-[/]"
        
        # Last sync time
        if store.last_sync_at:
            time_ago = datetime.now() - store.last_sync_at
            if time_ago < timedelta(hours=1):
                last_sync = f"{time_ago.seconds // 60}m ago"
            elif time_ago < timedelta(days=1):
                last_sync = f"{time_ago.seconds // 3600}h ago"
            else:
                last_sync = f"{time_ago.days}d ago"
        else:
            last_sync = "[dim]Never[/]"
        
        # Alert indicator
        alert = ""
        if store.consecutive_failures >= 3:
            alert = "[red]⚠ CRITICAL[/]"
        elif store.consecutive_failures >= 1:
            alert = "[yellow]⚠[/]"
        
        table.add_row(
            store.store_name,
            status,
            last_sync,
            str(store.items_in_sortly),
            str(store.items_updated_last),
            f"[red]{store.items_failed_last}[/]" if store.items_failed_last else "0",
            alert
        )
    
    if not stores:
        table.add_row("[dim]No store data yet[/]", "", "", "", "", "", "")
    
    return Panel(table, title=f"[bold]Store Status[/] ({len(stores)} stores)")


def create_history_panel(tracker: StatusTracker) -> Panel:
    """Create recent sync history panel."""
    history = tracker.get_run_history(limit=8)
    
    table = Table(box=None, show_header=True, header_style="dim")
    table.add_column("Time")
    table.add_column("Status")
    table.add_column("Duration")
    table.add_column("Updated")
    
    for run in history:
        if run.status == "success":
            status = "[green]Success[/]"
        elif run.status == "failed":
            status = "[red]Failed[/]"
        elif run.status == "running":
            status = "[yellow]Running[/]"
        else:
            status = run.status
        
        duration = f"{run.duration_seconds:.0f}s" if run.duration_seconds else "-"
        
        table.add_row(
            run.started_at.strftime("%m-%d %H:%M"),
            status,
            duration,
            str(run.items_updated)
        )
    
    if not history:
        table.add_row("[dim]No history[/]", "", "", "")
    
    return Panel(table, title="[bold]Recent History[/]")


def create_dashboard(tracker: StatusTracker) -> Layout:
    """Create the full dashboard layout."""
    layout = Layout()
    
    layout.split(
        Layout(name="header", size=3),
        Layout(name="body"),
        Layout(name="footer", size=3)
    )
    
    layout["body"].split_row(
        Layout(name="left", ratio=1),
        Layout(name="right", ratio=2)
    )
    
    layout["left"].split(
        Layout(name="status"),
        Layout(name="stats")
    )
    
    layout["right"].split(
        Layout(name="stores", ratio=2),
        Layout(name="history", ratio=1)
    )
    
    # Fill in panels
    layout["header"].update(create_header())
    layout["status"].update(create_system_status(tracker))
    layout["stats"].update(create_stats_panel(tracker))
    layout["stores"].update(create_store_table(tracker))
    layout["history"].update(create_history_panel(tracker))
    layout["footer"].update(Panel(
        "[dim]Press [bold]q[/] to quit | [bold]r[/] to refresh | [bold]s[/] to start sync[/]",
        style="dim"
    ))
    
    return layout


def run_dashboard(config_path: Path = Path("config.json"), watch: bool = False):
    """Run the dashboard."""
    tracker = StatusTracker()
    
    if watch:
        # Live updating dashboard
        with Live(create_dashboard(tracker), refresh_per_second=1, screen=True) as live:
            try:
                while True:
                    live.update(create_dashboard(tracker))
                    import time
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
    else:
        # Single render
        console.print(create_dashboard(tracker))


def print_status_summary(tracker: StatusTracker):
    """Print a compact status summary (for CLI)."""
    current = tracker.get_current_run()
    last = tracker.get_last_run()
    stores = tracker.get_all_store_status()
    
    console.print()
    
    # Overall status
    if current:
        console.print(f"[yellow]● Sync in progress[/] - {current.stores_completed}/{current.stores_total} stores")
    elif last:
        status_color = "green" if last.status == "success" else "red"
        console.print(f"[{status_color}]● Last sync: {last.status}[/]")
        console.print(f"  Completed: {last.completed_at.strftime('%Y-%m-%d %H:%M:%S')}")
        console.print(f"  Duration: {last.duration_seconds:.0f}s | Updated: {last.items_updated} items")
    else:
        console.print("[dim]● No sync history[/]")
    
    # Problem stores
    problem_stores = [s for s in stores if s.consecutive_failures > 0]
    if problem_stores:
        console.print(f"\n[yellow]⚠ {len(problem_stores)} store(s) with failures:[/]")
        for store in problem_stores:
            console.print(f"  • {store.store_name}: {store.consecutive_failures} consecutive failures")
    
    # Quick stats
    stats = tracker.get_stats(days=7)
    console.print(f"\n[dim]Last 7 days: {stats['successful_runs']}/{stats['total_runs']} successful, {stats['total_items_updated']} items updated[/]")
    console.print()


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Sortly Sync Dashboard")
    parser.add_argument("--watch", "-w", action="store_true", help="Live updating dashboard")
    parser.add_argument("--summary", "-s", action="store_true", help="Print compact summary")
    
    args = parser.parse_args()
    
    tracker = StatusTracker()
    
    if args.summary:
        print_status_summary(tracker)
    else:
        run_dashboard(watch=args.watch)
