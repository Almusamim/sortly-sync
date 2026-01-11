#!/usr/bin/env python3
"""
Sortly Folder Mapper

Fetches all folders from Sortly and generates store configuration.
Run this once during setup to get folder IDs for your config.
"""

import asyncio
import json
import re
import sys
from pathlib import Path

from rich.console import Console
from rich.tree import Tree

from sortly import SortlyClient

console = Console()


def slugify(text: str) -> str:
    """Convert text to a clean slug for config keys."""
    text = text.lower()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_]+', '_', text)
    return text.strip('_')


def build_tree(folders: list[dict], parent_id: int | None = None) -> list[dict]:
    """Build hierarchical tree from flat folder list."""
    tree = []
    for folder in folders:
        if folder.get("parent_id") == parent_id:
            children = build_tree(folders, folder["id"])
            tree.append({
                **folder,
                "children": children
            })
    return tree


def print_tree(tree: list[dict], rich_tree: Tree | None = None, depth: int = 0) -> Tree:
    """Print folder tree using rich."""
    if rich_tree is None:
        rich_tree = Tree("📁 All Items")
    
    for folder in tree:
        branch = rich_tree.add(f"📁 {folder['name']} [dim](ID: {folder['id']})[/dim]")
        if folder.get("children"):
            print_tree(folder["children"], branch, depth + 1)
    
    return rich_tree


def generate_config(tree: list[dict], depth: int = 0) -> dict:
    """Generate store config from folder tree."""
    stores = {}
    
    for folder in tree:
        # Typically stores are at depth 1 or 2 (Region > Store)
        if depth >= 1:
            key = slugify(folder["name"])
            stores[key] = {
                "database_file": f"{key}_ROWriter.mdf",
                "sortly_folder_id": folder["id"],
                "sortly_folder_name": folder["name"]
            }
        
        # Recurse into children
        if folder.get("children"):
            child_stores = generate_config(folder["children"], depth + 1)
            stores.update(child_stores)
    
    return stores


async def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Map Sortly folders to generate config")
    parser.add_argument("--token", "-t", required=True, help="Sortly API token")
    parser.add_argument("--output", "-o", help="Output config file")
    parser.add_argument("--format", "-f", choices=["tree", "json", "config"], default="tree",
                       help="Output format")
    
    args = parser.parse_args()
    
    console.print("[bold]Fetching Sortly folders...[/bold]")
    
    async with SortlyClient(args.token) as sortly:
        folders = await sortly.get_all_folders()
    
    console.print(f"Found {len(folders)} folders\n")
    
    tree = build_tree(folders)
    
    if args.format == "tree":
        rich_tree = print_tree(tree)
        console.print(rich_tree)
        
    elif args.format == "json":
        output = json.dumps(tree, indent=2)
        if args.output:
            Path(args.output).write_text(output)
            console.print(f"Written to {args.output}")
        else:
            print(output)
            
    elif args.format == "config":
        stores = generate_config(tree)
        
        config = {
            "sortly": {
                "api_token": "${SORTLY_API_TOKEN}"
            },
            "database_path": "/var/data/rowriter",
            "database": {
                "server": "localhost",
                "username": "sa",
                "password": "${DB_PASSWORD}",
                "inventory_table": "Inventory",
                "sku_column": "PartNumber",
                "quantity_column": "QtyOnHand"
            },
            "stores": stores,
            "alerts": {
                "email": {"enabled": False},
                "slack": {"enabled": False}
            }
        }
        
        output = json.dumps(config, indent=2)
        
        if args.output:
            Path(args.output).write_text(output)
            console.print(f"[green]Config written to {args.output}[/green]")
            console.print("\n[yellow]Next steps:[/yellow]")
            console.print("1. Update database_file values to match your actual .mdf filenames")
            console.print("2. Verify inventory_table, sku_column, quantity_column match your schema")
            console.print("3. Set environment variables: SORTLY_API_TOKEN, DB_PASSWORD")
        else:
            print(output)


if __name__ == "__main__":
    asyncio.run(main())
