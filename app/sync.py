#!/usr/bin/env python3
"""
Sync Engine Module

This is the core synchronization engine that orchestrates the entire
inventory sync process between ROWriter and Sortly.

Process Flow:
    1. Load configuration
    2. For each store:
       a. Fetch items from Sortly folder
       b. Attach ROWriter database
       c. Query inventory for matching SKUs
       d. Compare quantities
       e. Update changed items in Sortly
       f. Detach database
    3. Generate report and send alerts

Design Decisions:
    - "Sortly-first" approach: We fetch items from Sortly first, then
      only query ROWriter for those specific SKUs. This is more efficient
      because Sortly has ~5K items while ROWriter has ~500K.
    
    - Delta updates: We only update items where the quantity actually
      changed, reducing API calls and rate limit usage.
    
    - Per-store isolation: Each store's database is attached, queried,
      and detached independently to avoid cross-contamination.

Example Usage:
    ```python
    from sync import run_sync
    
    stats = await run_sync(
        config_path=Path("config.json"),
        stores=["marlboro", "freehold"],  # Optional filter
        dry_run=False
    )
    
    print(f"Updated {stats['totals']['items_updated']} items")
    ```

Author: Your Company
Version: 1.0.0
"""

import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

from config import load_config, get_log_path, get_data_path
from sortly import SortlyClient, extract_sku
from database import ROWriterDB, DatabaseError
from alerts import send_alert

# Type checking imports (avoid circular imports)
if TYPE_CHECKING:
    from status import StatusTracker

# Configure logging
logger = logging.getLogger(__name__)
console = Console()


# =============================================================================
# Store Sync Logic
# =============================================================================

async def sync_store(
    client: SortlyClient,
    store_key: str,
    store_config: dict,
    db_config: dict,
    database_path: Path,
    dry_run: bool = False,
) -> dict:
    """
    Synchronize inventory for a single store.
    
    This function handles the complete sync process for one store:
    1. Fetch items from the store's Sortly folder
    2. Attach the store's ROWriter database
    3. Query inventory for SKUs that exist in Sortly
    4. Update changed quantities in Sortly
    
    Args:
        client: Authenticated SortlyClient instance
        store_key: Store identifier (e.g., "marlboro")
        store_config: Store-specific config (database_file, sortly_folder_id)
        db_config: Database connection config (server, username, password)
        database_path: Path to directory containing MDF files
        dry_run: If True, don't actually update Sortly
        
    Returns:
        Statistics dictionary:
        {
            "store": str,
            "status": "success" | "failed" | "skipped",
            "items_in_sortly": int,
            "items_matched": int,
            "items_updated": int,
            "items_skipped": int,
            "items_failed": int,
            "error": str | None,
            "duration_seconds": float
        }
    """
    start_time = datetime.now()
    store_name = store_config.get("sortly_folder_name", store_key)
    
    stats = {
        "store": store_key,
        "store_name": store_name,
        "status": "running",
        "items_in_sortly": 0,
        "items_in_rowriter": 0,
        "items_matched": 0,
        "items_updated": 0,
        "items_skipped": 0,
        "items_failed": 0,
        "error": None,
        "duration_seconds": 0,
    }
    
    logger.info(f"Starting sync for store: {store_name}")
    
    try:
        # =====================================================================
        # Step 1: Fetch items from Sortly folder
        # =====================================================================
        folder_id = store_config.get("sortly_folder_id")
        if not folder_id:
            raise ValueError(f"No sortly_folder_id configured for {store_key}")
        
        logger.debug(f"Fetching items from Sortly folder {folder_id}")
        sortly_items = await client.get_items_in_folder(folder_id)
        stats["items_in_sortly"] = len(sortly_items)
        
        if not sortly_items:
            logger.info(f"No items found in Sortly folder for {store_name}")
            stats["status"] = "success"
            return stats
        
        # Build SKU -> Sortly item mapping
        # This allows us to quickly look up items by SKU
        sortly_by_sku: dict[str, dict] = {}
        for item in sortly_items:
            sku = extract_sku(item)
            if sku:
                sortly_by_sku[sku] = item
        
        logger.info(f"Found {len(sortly_by_sku)} items with SKUs in Sortly")
        
        # =====================================================================
        # Step 2: Query ROWriter database for matching SKUs
        # =====================================================================
        mdf_file = store_config.get("database_file")
        if not mdf_file:
            raise ValueError(f"No database_file configured for {store_key}")
        
        bak_path = Path(database_path) / mdf_file
        
        # Get inventory tables configuration
        inventory_tables = db_config.get("inventory_tables", [])
        
        # If no multi-table config, use legacy single table
        if not inventory_tables:
            inventory_tables = [{
                "table": db_config.get("inventory_table", "inv"),
                "sku_column": db_config.get("sku_column", "PartNumber"),
                "qty_column": db_config.get("quantity_column", "QtyOnHand")
            }]
        
        # Get inventory from ROWriter (only for SKUs that exist in Sortly)
        async with ROWriterDB(bak_path, db_config) as db:
            # Use multi-table query
            rowriter_inventory = await db.get_inventory_for_skus_multi_table(
                list(sortly_by_sku.keys()),
                inventory_tables
            )
        
        stats["items_in_rowriter"] = len(rowriter_inventory)
        logger.info(f"Found {len(rowriter_inventory)} matching items in ROWriter")
        
        # =====================================================================
        # Step 3: Compare and update quantities
        # =====================================================================
        updates_needed = []
        
        for sku, rowriter_qty in rowriter_inventory.items():
            if sku not in sortly_by_sku:
                continue  # SKU not in Sortly (shouldn't happen, but safety check)
            
            sortly_item = sortly_by_sku[sku]
            sortly_qty = sortly_item.get("quantity", 0) or 0
            
            stats["items_matched"] += 1
            
            # Check if quantity changed
            if sortly_qty != rowriter_qty:
                updates_needed.append({
                    "item_id": sortly_item["id"],
                    "sku": sku,
                    "name": sortly_item.get("name", "Unknown"),
                    "old_qty": sortly_qty,
                    "new_qty": rowriter_qty,
                })
            else:
                stats["items_skipped"] += 1
        
        logger.info(f"Found {len(updates_needed)} items needing quantity updates")
        
        # =====================================================================
        # Step 4: Apply updates to Sortly
        # =====================================================================
        if dry_run:
            logger.info(f"[DRY RUN] Would update {len(updates_needed)} items")
            stats["items_updated"] = len(updates_needed)
            stats["status"] = "success"
            
            # Log what would be updated
            for update in updates_needed[:5]:  # Show first 5
                logger.debug(
                    f"  Would update {update['sku']}: "
                    f"{update['old_qty']} → {update['new_qty']}"
                )
            if len(updates_needed) > 5:
                logger.debug(f"  ... and {len(updates_needed) - 5} more")
        else:
            # Actually update items
            for update in updates_needed:
                try:
                    await client.update_quantity(
                        item_id=update["item_id"],
                        quantity=update["new_qty"]
                    )
                    stats["items_updated"] += 1
                    
                    logger.debug(
                        f"Updated {update['sku']}: "
                        f"{update['old_qty']} → {update['new_qty']}"
                    )
                    
                except Exception as e:
                    stats["items_failed"] += 1
                    logger.error(f"Failed to update {update['sku']}: {e}")
            
            stats["status"] = "success" if stats["items_failed"] == 0 else "partial"
        
        logger.info(
            f"Store {store_name} sync complete: "
            f"{stats['items_updated']} updated, "
            f"{stats['items_skipped']} unchanged, "
            f"{stats['items_failed']} failed"
        )
        
    except FileNotFoundError as e:
        stats["status"] = "failed"
        stats["error"] = f"Database file not found: {e}"
        logger.error(f"Store {store_name} failed: {stats['error']}")
        
    except DatabaseError as e:
        stats["status"] = "failed"
        stats["error"] = f"Database error: {e}"
        logger.error(f"Store {store_name} failed: {stats['error']}")
        
    except Exception as e:
        stats["status"] = "failed"
        stats["error"] = str(e)
        logger.exception(f"Store {store_name} failed with unexpected error")
    
    finally:
        stats["duration_seconds"] = (datetime.now() - start_time).total_seconds()
    
    return stats


# =============================================================================
# Main Sync Orchestrator
# =============================================================================

async def run_sync(
    config_path: Path = None,
    stores: list[str] | None = None,
    dry_run: bool = False,
    tracker: "StatusTracker | None" = None,
    quiet: bool = False,
) -> dict:
    """
    Run the full inventory synchronization.
    
    This is the main entry point for running a sync. It:
    1. Loads configuration
    2. Initializes the Sortly client
    3. Iterates through all configured stores
    4. Collects statistics and generates reports
    5. Sends alerts on completion
    
    Args:
        config_path: Path to config.json (default: auto-detect)
        stores: Optional list of store keys to sync (None = all stores)
        dry_run: If True, don't actually update Sortly
        tracker: Optional StatusTracker for persistent state
        quiet: If True, suppress console output
        
    Returns:
        Complete statistics dictionary:
        {
            "started_at": ISO timestamp,
            "completed_at": ISO timestamp,
            "duration_seconds": float,
            "success": bool,
            "dry_run": bool,
            "stores": [store_stats, ...],
            "totals": {
                "stores_processed": int,
                "stores_succeeded": int,
                "stores_failed": int,
                "items_checked": int,
                "items_updated": int,
                "items_skipped": int,
                "items_failed": int,
            },
            "errors": [error_messages],
        }
    """
    start_time = datetime.now()
    
    # Load configuration
    if config_path is None:
        from config import get_config_path
        config_path = get_config_path()
    
    config = load_config(config_path)
    
    # Initialize statistics
    all_stats = {
        "started_at": start_time.isoformat(),
        "completed_at": None,
        "duration_seconds": 0,
        "success": True,
        "dry_run": dry_run,
        "stores": [],
        "totals": {
            "stores_processed": 0,
            "stores_succeeded": 0,
            "stores_failed": 0,
            "items_checked": 0,
            "items_updated": 0,
            "items_skipped": 0,
            "items_failed": 0,
        },
        "errors": [],
    }
    
    # Filter stores if specified
    store_configs = config.get("stores", {})
    if stores:
        store_configs = {k: v for k, v in store_configs.items() if k in stores}
        if not store_configs:
            logger.warning(f"No matching stores found for filter: {stores}")
    
    # Initialize tracker
    if tracker is None:
        from status import StatusTracker
        tracker = StatusTracker(db_path=get_data_path() / "status.db")
    
    run_id = tracker.start_run(len(store_configs)) if not dry_run else None
    
    # Display header
    if not quiet:
        console.print(f"\n[bold blue]Sortly Inventory Sync[/bold blue]")
        console.print(f"Stores: {len(store_configs)}")
        if dry_run:
            console.print("[yellow]DRY RUN - no changes will be made[/yellow]")
        console.print()
    
    # Run sync for each store
    async with SortlyClient(config["sortly"]["api_token"]) as client:
        
        # Get database config and path
        db_config = config.get("database", {})
        database_path = Path(config.get("database_path", get_data_path() / "bak"))
        
        # Create progress display
        if not quiet:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                console=console,
            ) as progress:
                task = progress.add_task("Syncing stores...", total=len(store_configs))
                
                for store_key, store_config in store_configs.items():
                    store_name = store_config.get("sortly_folder_name", store_key)
                    progress.update(task, description=f"Syncing {store_name}...")
                    
                    # Track in database
                    store_sync_id = None
                    if run_id and not dry_run:
                        store_sync_id = tracker.start_store_sync(run_id, store_key, store_name)
                    
                    # Run store sync
                    store_stats = await sync_store(
                        client=client,
                        store_key=store_key,
                        store_config=store_config,
                        db_config=db_config,
                        database_path=database_path,
                        dry_run=dry_run,
                    )
                    
                    # Record results
                    all_stats["stores"].append(store_stats)
                    all_stats["totals"]["stores_processed"] += 1
                    all_stats["totals"]["items_checked"] += store_stats["items_matched"]
                    all_stats["totals"]["items_updated"] += store_stats["items_updated"]
                    all_stats["totals"]["items_skipped"] += store_stats["items_skipped"]
                    all_stats["totals"]["items_failed"] += store_stats["items_failed"]
                    
                    if store_stats["status"] == "success":
                        all_stats["totals"]["stores_succeeded"] += 1
                    else:
                        all_stats["totals"]["stores_failed"] += 1
                        if store_stats["error"]:
                            all_stats["errors"].append(f"{store_name}: {store_stats['error']}")
                    
                    # Update tracker
                    if store_sync_id and not dry_run:
                        tracker.complete_store_sync(
                            store_sync_id=store_sync_id,
                            store_key=store_key,
                            status=store_stats["status"],
                            items_updated=store_stats["items_updated"],
                            items_failed=store_stats["items_failed"],
                            items_in_sortly=store_stats["items_in_sortly"],
                            error_message=store_stats["error"],
                        )
                    
                    # Update run totals
                    if run_id and not dry_run:
                        tracker.update_run(
                            run_id,
                            stores_completed=all_stats["totals"]["stores_processed"],
                            items_checked=all_stats["totals"]["items_checked"],
                            items_updated=all_stats["totals"]["items_updated"],
                            items_failed=all_stats["totals"]["items_failed"],
                        )
                    
                    progress.advance(task)
        else:
            # Quiet mode - no progress display
            for store_key, store_config in store_configs.items():
                store_stats = await sync_store(
                    client=client,
                    store_key=store_key,
                    store_config=store_config,
                    db_config=db_config,
                    database_path=database_path,
                    dry_run=dry_run,
                )
                
                all_stats["stores"].append(store_stats)
                all_stats["totals"]["stores_processed"] += 1
                all_stats["totals"]["items_checked"] += store_stats["items_matched"]
                all_stats["totals"]["items_updated"] += store_stats["items_updated"]
                all_stats["totals"]["items_skipped"] += store_stats["items_skipped"]
                all_stats["totals"]["items_failed"] += store_stats["items_failed"]
                
                if store_stats["status"] == "success":
                    all_stats["totals"]["stores_succeeded"] += 1
                else:
                    all_stats["totals"]["stores_failed"] += 1
                    if store_stats["error"]:
                        all_stats["errors"].append(f"{store_key}: {store_stats['error']}")
    
    # Finalize statistics
    end_time = datetime.now()
    all_stats["completed_at"] = end_time.isoformat()
    all_stats["duration_seconds"] = (end_time - start_time).total_seconds()
    all_stats["success"] = all_stats["totals"]["stores_failed"] == 0
    
    # Complete run tracking
    if run_id and not dry_run:
        tracker.complete_run(
            run_id,
            status="success" if all_stats["success"] else "failed",
            error_message="; ".join(all_stats["errors"][:3]) if all_stats["errors"] else None,
        )
    
    # Save log file
    log_path = get_log_path() / "runs"
    log_path.mkdir(parents=True, exist_ok=True)
    log_file = log_path / f"sync_{start_time.strftime('%Y%m%d_%H%M%S')}.json"
    
    with open(log_file, "w") as f:
        json.dump(all_stats, f, indent=2, default=str)
    
    logger.info(f"Sync log saved to {log_file}")
    
    # Send alerts
    if not dry_run:
        await _send_completion_alert(config, all_stats)
    
    # Display summary
    if not quiet:
        _print_summary(all_stats)
    
    return all_stats


def _print_summary(stats: dict) -> None:
    """Print sync summary to console."""
    console.print()
    
    if stats["success"]:
        console.print("[bold green]✓ Sync completed successfully[/bold green]")
    else:
        console.print("[bold red]✗ Sync completed with errors[/bold red]")
    
    totals = stats["totals"]
    console.print(f"  Stores: {totals['stores_succeeded']}/{totals['stores_processed']} successful")
    console.print(f"  Items updated: {totals['items_updated']}")
    console.print(f"  Items unchanged: {totals['items_skipped']}")
    
    if totals["items_failed"]:
        console.print(f"  [red]Items failed: {totals['items_failed']}[/red]")
    
    console.print(f"  Duration: {stats['duration_seconds']:.1f}s")
    
    if stats["errors"]:
        console.print("\n[red]Errors:[/red]")
        for error in stats["errors"][:5]:
            console.print(f"  • {error}")


async def _send_completion_alert(config: dict, stats: dict) -> None:
    """Send completion notification."""
    alerts_config = config.get("alerts", {})
    
    # Check if we should send alerts
    if not alerts_config:
        return
    
    notify_success = alerts_config.get("notify_on_success", False)
    
    if stats["success"] and not notify_success:
        return  # Don't notify on success unless configured
    
    # Build message
    totals = stats["totals"]
    
    if stats["success"]:
        subject = "✅ Sortly Sync Completed"
        message = (
            f"Sync completed successfully.\n\n"
            f"Stores: {totals['stores_processed']}\n"
            f"Items updated: {totals['items_updated']}\n"
            f"Duration: {stats['duration_seconds']:.0f}s"
        )
    else:
        subject = "❌ Sortly Sync Failed"
        message = (
            f"Sync completed with errors.\n\n"
            f"Stores failed: {totals['stores_failed']}/{totals['stores_processed']}\n"
            f"Items updated: {totals['items_updated']}\n"
            f"Items failed: {totals['items_failed']}\n\n"
            f"Errors:\n" + "\n".join(f"• {e}" for e in stats["errors"][:5])
        )
    
    await send_alert(alerts_config, subject=subject, message=message)


# =============================================================================
# Module Testing
# =============================================================================

if __name__ == "__main__":
    """Quick test when running this file directly."""
    import argparse
    
    parser = argparse.ArgumentParser(description="Run inventory sync")
    parser.add_argument("--config", "-c", default="config/config.json")
    parser.add_argument("--store", "-s", action="append", help="Sync specific store(s)")
    parser.add_argument("--dry-run", "-n", action="store_true")
    parser.add_argument("--verbose", "-v", action="store_true")
    
    args = parser.parse_args()
    
    # Configure logging
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    
    # Run sync
    stats = asyncio.run(run_sync(
        config_path=Path(args.config),
        stores=args.store,
        dry_run=args.dry_run,
    ))
    
    # Exit with error code if failed
    import sys
    sys.exit(0 if stats["success"] else 1)
