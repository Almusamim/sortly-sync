#!/usr/bin/env python3
"""
ROWriter Schema Analyzer

This tool performs deep analysis of ROWriter database structure to understand:
- All inventory-related tables
- Table relationships and foreign keys
- Column structures and data types
- Sample data to understand what each table stores
- Which tables contain actual stock quantities

Usage:
    python analyze_rowriter.py /path/to/backup.bak

Output:
    Detailed report of inventory structure with recommendations
    for which tables/columns to use for sync.

Author: Your Company
Version: 1.0.0
"""

import asyncio
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from database import ROWriterDB, test_connection

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)


class ROWriterAnalyzer:
    """
    Deep analyzer for ROWriter database structure.
    
    Discovers and analyzes all inventory-related tables to understand
    the data model and recommend the best approach for syncing.
    """
    
    # Keywords that suggest inventory-related tables
    INVENTORY_TABLE_KEYWORDS = [
        'inv', 'inventory', 'stock', 'part', 'product', 'item',
        'tire', 'qty', 'quantity', 'warehouse', 'bin', 'location'
    ]
    
    # Keywords that suggest SKU/part number columns
    SKU_COLUMN_KEYWORDS = [
        'partnumber', 'partno', 'part_number', 'part_no', 'partnum',
        'sku', 'itemno', 'item_no', 'itemcode', 'item_code',
        'productcode', 'product_code', 'upc', 'barcode', 'pn'
    ]
    
    # Keywords that suggest quantity columns
    QTY_COLUMN_KEYWORDS = [
        'qtyonhand', 'qty_on_hand', 'quantityonhand', 'quantity_on_hand',
        'qty', 'quantity', 'stock', 'onhand', 'on_hand', 'available',
        'instock', 'in_stock', 'count', 'units', 'balance'
    ]
    
    # Keywords that suggest description columns
    DESC_COLUMN_KEYWORDS = [
        'description', 'desc', 'name', 'title', 'partname', 'itemname',
        'productname', 'label'
    ]
    
    def __init__(self, db: ROWriterDB):
        self.db = db
        self.analysis_results = {
            "analyzed_at": datetime.now().isoformat(),
            "database_file": str(db.bak_path),
            "all_tables": [],
            "inventory_tables": [],
            "relationships": [],
            "recommendations": []
        }
    
    async def analyze(self) -> dict:
        """Run complete analysis and return results."""
        logger.info("Starting ROWriter database analysis...")
        
        # Step 1: Get all tables
        await self._discover_tables()
        
        # Step 2: Find inventory-related tables
        await self._find_inventory_tables()
        
        # Step 3: Analyze each inventory table in detail
        await self._analyze_inventory_tables()
        
        # Step 4: Find relationships between tables
        await self._find_relationships()
        
        # Step 5: Analyze sample data
        await self._analyze_sample_data()
        
        # Step 6: Generate recommendations
        self._generate_recommendations()
        
        return self.analysis_results
    
    async def _discover_tables(self):
        """Get all tables in the database."""
        logger.info("Discovering all tables...")
        
        sql = """
            SELECT 
                t.TABLE_NAME,
                (SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS c 
                 WHERE c.TABLE_NAME = t.TABLE_NAME) as column_count
            FROM INFORMATION_SCHEMA.TABLES t
            WHERE t.TABLE_TYPE = 'BASE TABLE'
            ORDER BY t.TABLE_NAME
        """
        
        rows = await self.db.execute(sql)
        self.analysis_results["all_tables"] = [
            {"name": r["TABLE_NAME"], "columns": r["column_count"]}
            for r in rows
        ]
        
        logger.info(f"Found {len(rows)} tables")
    
    async def _find_inventory_tables(self):
        """Identify tables that are likely inventory-related."""
        logger.info("Identifying inventory-related tables...")
        
        inventory_tables = []
        
        for table in self.analysis_results["all_tables"]:
            table_name = table["name"]
            table_lower = table_name.lower()
            
            # Check if table name contains inventory keywords
            is_inventory = any(
                kw in table_lower 
                for kw in self.INVENTORY_TABLE_KEYWORDS
            )
            
            if is_inventory:
                inventory_tables.append(table_name)
        
        # Also check tables by column names
        for table in self.analysis_results["all_tables"]:
            table_name = table["name"]
            if table_name in inventory_tables:
                continue
            
            # Get columns
            columns = await self._get_table_columns(table_name)
            col_names = [c["name"].lower() for c in columns]
            
            # Check for SKU + Quantity columns together
            has_sku = any(
                any(kw in col for kw in self.SKU_COLUMN_KEYWORDS)
                for col in col_names
            )
            has_qty = any(
                any(kw in col for kw in self.QTY_COLUMN_KEYWORDS)
                for col in col_names
            )
            
            if has_sku and has_qty:
                inventory_tables.append(table_name)
        
        self.analysis_results["inventory_tables"] = inventory_tables
        logger.info(f"Found {len(inventory_tables)} inventory-related tables: {inventory_tables}")
    
    async def _get_table_columns(self, table_name: str) -> list[dict]:
        """Get detailed column information for a table."""
        sql = """
            SELECT 
                c.COLUMN_NAME as name,
                c.DATA_TYPE as type,
                c.CHARACTER_MAXIMUM_LENGTH as max_length,
                c.NUMERIC_PRECISION as precision,
                c.NUMERIC_SCALE as scale,
                c.IS_NULLABLE as nullable,
                c.COLUMN_DEFAULT as default_value,
                COLUMNPROPERTY(OBJECT_ID(c.TABLE_NAME), c.COLUMN_NAME, 'IsIdentity') as is_identity
            FROM INFORMATION_SCHEMA.COLUMNS c
            WHERE c.TABLE_NAME = ?
            ORDER BY c.ORDINAL_POSITION
        """
        
        rows = await self.db.execute(sql, (table_name,))
        return [dict(r) for r in rows]
    
    async def _analyze_inventory_tables(self):
        """Analyze each inventory table in detail."""
        logger.info("Analyzing inventory table structures...")
        
        detailed_analysis = []
        
        for table_name in self.analysis_results["inventory_tables"]:
            logger.info(f"  Analyzing {table_name}...")
            
            # Get columns
            columns = await self._get_table_columns(table_name)
            
            # Get row count
            count_sql = f"SELECT COUNT(*) as cnt FROM [{table_name}]"
            count_result = await self.db.execute(count_sql)
            row_count = count_result[0]["cnt"] if count_result else 0
            
            # Identify key columns
            sku_columns = []
            qty_columns = []
            desc_columns = []
            
            for col in columns:
                col_lower = col["name"].lower()
                
                if any(kw in col_lower for kw in self.SKU_COLUMN_KEYWORDS):
                    sku_columns.append(col["name"])
                if any(kw in col_lower for kw in self.QTY_COLUMN_KEYWORDS):
                    qty_columns.append(col["name"])
                if any(kw in col_lower for kw in self.DESC_COLUMN_KEYWORDS):
                    desc_columns.append(col["name"])
            
            # Get primary key
            pk_sql = """
                SELECT COLUMN_NAME
                FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
                WHERE TABLE_NAME = ? 
                AND CONSTRAINT_NAME LIKE 'PK_%'
                ORDER BY ORDINAL_POSITION
            """
            pk_result = await self.db.execute(pk_sql, (table_name,))
            primary_key = [r["COLUMN_NAME"] for r in pk_result]
            
            analysis = {
                "table_name": table_name,
                "row_count": row_count,
                "columns": columns,
                "primary_key": primary_key,
                "likely_sku_columns": sku_columns,
                "likely_qty_columns": qty_columns,
                "likely_desc_columns": desc_columns
            }
            
            detailed_analysis.append(analysis)
        
        self.analysis_results["inventory_table_details"] = detailed_analysis
    
    async def _find_relationships(self):
        """Find foreign key relationships between tables."""
        logger.info("Finding table relationships...")
        
        sql = """
            SELECT 
                fk.name AS constraint_name,
                OBJECT_NAME(fk.parent_object_id) AS from_table,
                COL_NAME(fkc.parent_object_id, fkc.parent_column_id) AS from_column,
                OBJECT_NAME(fk.referenced_object_id) AS to_table,
                COL_NAME(fkc.referenced_object_id, fkc.referenced_column_id) AS to_column
            FROM sys.foreign_keys fk
            INNER JOIN sys.foreign_key_columns fkc 
                ON fk.object_id = fkc.constraint_object_id
            ORDER BY from_table, to_table
        """
        
        try:
            rows = await self.db.execute(sql)
            
            relationships = []
            for r in rows:
                relationships.append({
                    "from_table": r["from_table"],
                    "from_column": r["from_column"],
                    "to_table": r["to_table"],
                    "to_column": r["to_column"]
                })
            
            self.analysis_results["relationships"] = relationships
            logger.info(f"Found {len(relationships)} foreign key relationships")
            
        except Exception as e:
            logger.warning(f"Could not retrieve relationships: {e}")
    
    async def _analyze_sample_data(self):
        """Get sample data from inventory tables to understand content."""
        logger.info("Analyzing sample data...")
        
        for table_detail in self.analysis_results.get("inventory_table_details", []):
            table_name = table_detail["table_name"]
            
            # Get sample rows
            sample_sql = f"SELECT TOP 5 * FROM [{table_name}]"
            
            try:
                sample_rows = await self.db.execute(sample_sql)
                
                # Convert to serializable format
                samples = []
                for row in sample_rows:
                    sample = {}
                    for key, value in row.items():
                        if value is None:
                            sample[key] = None
                        elif isinstance(value, (int, float, str, bool)):
                            sample[key] = value
                        else:
                            sample[key] = str(value)
                    samples.append(sample)
                
                table_detail["sample_data"] = samples
                
                # Analyze quantity column statistics
                for qty_col in table_detail.get("likely_qty_columns", []):
                    stats_sql = f"""
                        SELECT 
                            MIN([{qty_col}]) as min_qty,
                            MAX([{qty_col}]) as max_qty,
                            AVG(CAST([{qty_col}] as FLOAT)) as avg_qty,
                            COUNT(*) as total_rows,
                            COUNT(CASE WHEN [{qty_col}] > 0 THEN 1 END) as positive_qty_rows,
                            COUNT(CASE WHEN [{qty_col}] = 0 THEN 1 END) as zero_qty_rows,
                            COUNT(CASE WHEN [{qty_col}] < 0 THEN 1 END) as negative_qty_rows
                        FROM [{table_name}]
                    """
                    try:
                        stats = await self.db.execute(stats_sql)
                        if stats:
                            table_detail[f"qty_stats_{qty_col}"] = dict(stats[0])
                    except:
                        pass
                
            except Exception as e:
                logger.warning(f"Could not get sample data from {table_name}: {e}")
                table_detail["sample_data"] = []
    
    def _generate_recommendations(self):
        """Generate recommendations based on analysis."""
        logger.info("Generating recommendations...")
        
        recommendations = []
        
        # Analyze each inventory table
        inv_tables = self.analysis_results.get("inventory_table_details", [])
        
        # Find the "main" inventory table
        main_candidates = []
        for table in inv_tables:
            score = 0
            name_lower = table["table_name"].lower()
            
            # Higher score for tables named just "inv" or "inventory"
            if name_lower in ["inv", "inventory"]:
                score += 100
            
            # Score based on row count
            score += min(table["row_count"] / 1000, 50)  # Max 50 points for large tables
            
            # Score for having both SKU and QTY columns
            if table["likely_sku_columns"] and table["likely_qty_columns"]:
                score += 30
            
            main_candidates.append((table, score))
        
        main_candidates.sort(key=lambda x: x[1], reverse=True)
        
        if main_candidates:
            main_table = main_candidates[0][0]
            recommendations.append({
                "type": "main_inventory_table",
                "table": main_table["table_name"],
                "confidence": "high" if main_candidates[0][1] > 100 else "medium",
                "reason": f"Best candidate based on name and structure. Has {main_table['row_count']} rows.",
                "sku_column": main_table["likely_sku_columns"][0] if main_table["likely_sku_columns"] else "unknown",
                "qty_column": main_table["likely_qty_columns"][0] if main_table["likely_qty_columns"] else "unknown"
            })
        
        # Identify supplementary tables
        for table, score in main_candidates[1:]:
            name_lower = table["table_name"].lower()
            
            if "tire" in name_lower:
                recommendations.append({
                    "type": "tire_inventory",
                    "table": table["table_name"],
                    "reason": "Appears to be tire-specific inventory. May need separate handling.",
                    "row_count": table["row_count"]
                })
            elif "snap" in name_lower:
                recommendations.append({
                    "type": "inventory_snapshot",
                    "table": table["table_name"],
                    "reason": "May contain point-in-time snapshots or historical data. Check if this is current stock.",
                    "row_count": table["row_count"]
                })
            else:
                recommendations.append({
                    "type": "supplementary_inventory",
                    "table": table["table_name"],
                    "reason": "Additional inventory table. Investigate purpose.",
                    "row_count": table["row_count"]
                })
        
        # Check for potential data combination needs
        if len(inv_tables) > 1:
            recommendations.append({
                "type": "warning",
                "message": f"Multiple inventory tables found ({len(inv_tables)}). You may need to combine data from multiple tables.",
                "suggestion": "Compare sample data to understand what each table contains and whether they should be combined with UNION or JOIN."
            })
        
        self.analysis_results["recommendations"] = recommendations
    
    def print_report(self):
        """Print a formatted analysis report."""
        results = self.analysis_results
        
        print("\n" + "=" * 80)
        print("ROWriter Database Analysis Report")
        print("=" * 80)
        print(f"\nDatabase: {results['database_file']}")
        print(f"Analyzed: {results['analyzed_at']}")
        
        # All tables summary
        print(f"\n📊 Total Tables: {len(results['all_tables'])}")
        
        # Inventory tables
        print(f"\n📦 Inventory-Related Tables Found: {len(results['inventory_tables'])}")
        for table_name in results['inventory_tables']:
            print(f"   • {table_name}")
        
        # Detailed analysis
        print("\n" + "-" * 80)
        print("DETAILED TABLE ANALYSIS")
        print("-" * 80)
        
        for table in results.get("inventory_table_details", []):
            print(f"\n📋 Table: {table['table_name']}")
            print(f"   Rows: {table['row_count']:,}")
            print(f"   Primary Key: {', '.join(table['primary_key']) if table['primary_key'] else 'None detected'}")
            print(f"   Likely SKU columns: {', '.join(table['likely_sku_columns']) or 'None detected'}")
            print(f"   Likely QTY columns: {', '.join(table['likely_qty_columns']) or 'None detected'}")
            
            # Show quantity statistics
            for key, value in table.items():
                if key.startswith("qty_stats_"):
                    col_name = key.replace("qty_stats_", "")
                    print(f"\n   📈 Stats for {col_name}:")
                    print(f"      Min: {value.get('min_qty', 'N/A')}")
                    print(f"      Max: {value.get('max_qty', 'N/A')}")
                    print(f"      Avg: {value.get('avg_qty', 'N/A'):.2f}" if value.get('avg_qty') else "      Avg: N/A")
                    print(f"      Rows with qty > 0: {value.get('positive_qty_rows', 'N/A'):,}")
                    print(f"      Rows with qty = 0: {value.get('zero_qty_rows', 'N/A'):,}")
                    print(f"      Rows with qty < 0: {value.get('negative_qty_rows', 'N/A'):,}")
            
            # Show columns
            print(f"\n   All columns ({len(table['columns'])}):")
            for col in table['columns']:
                type_str = col['type']
                if col.get('max_length'):
                    type_str += f"({col['max_length']})"
                nullable = "NULL" if col.get('nullable') == 'YES' else "NOT NULL"
                print(f"      • {col['name']}: {type_str} {nullable}")
            
            # Show sample data
            if table.get('sample_data'):
                print(f"\n   Sample data (first row):")
                sample = table['sample_data'][0]
                for key, value in list(sample.items())[:10]:  # First 10 columns
                    display_value = str(value)[:50] if value else "NULL"
                    print(f"      {key}: {display_value}")
                if len(sample) > 10:
                    print(f"      ... and {len(sample) - 10} more columns")
        
        # Relationships
        if results.get("relationships"):
            print("\n" + "-" * 80)
            print("TABLE RELATIONSHIPS")
            print("-" * 80)
            for rel in results["relationships"]:
                print(f"   {rel['from_table']}.{rel['from_column']} → {rel['to_table']}.{rel['to_column']}")
        
        # Recommendations
        print("\n" + "-" * 80)
        print("💡 RECOMMENDATIONS")
        print("-" * 80)
        
        for rec in results.get("recommendations", []):
            rec_type = rec.get("type", "unknown")
            
            if rec_type == "main_inventory_table":
                print(f"\n✅ MAIN INVENTORY TABLE: {rec['table']}")
                print(f"   Confidence: {rec.get('confidence', 'unknown')}")
                print(f"   Recommended SKU column: {rec.get('sku_column')}")
                print(f"   Recommended QTY column: {rec.get('qty_column')}")
                print(f"   Reason: {rec.get('reason')}")
                
            elif rec_type == "tire_inventory":
                print(f"\n🚗 TIRE INVENTORY: {rec['table']}")
                print(f"   Rows: {rec.get('row_count', 'unknown'):,}")
                print(f"   {rec.get('reason')}")
                
            elif rec_type == "inventory_snapshot":
                print(f"\n📸 SNAPSHOT TABLE: {rec['table']}")
                print(f"   Rows: {rec.get('row_count', 'unknown'):,}")
                print(f"   {rec.get('reason')}")
                
            elif rec_type == "supplementary_inventory":
                print(f"\n📦 SUPPLEMENTARY: {rec['table']}")
                print(f"   Rows: {rec.get('row_count', 'unknown'):,}")
                print(f"   {rec.get('reason')}")
                
            elif rec_type == "warning":
                print(f"\n⚠️  WARNING: {rec.get('message')}")
                print(f"   Suggestion: {rec.get('suggestion')}")
        
        print("\n" + "=" * 80)


async def analyze_rowriter(bak_path: str, output_json: str = None) -> dict:
    """
    Main function to analyze a ROWriter backup file.
    
    Args:
        bak_path: Path to the .bak file
        output_json: Optional path to save JSON results
        
    Returns:
        Analysis results dictionary
    """
    config = {
        "server": os.environ.get("DB_SERVER", "sqlserver"),
        "username": os.environ.get("DB_USERNAME", "sa"),
        "password": os.environ.get("DB_PASSWORD", ""),
        "keep_database": False  # Clean up after analysis
    }
    
    if not config["password"]:
        raise ValueError("DB_PASSWORD environment variable required")
    
    async with ROWriterDB(bak_path, config) as db:
        analyzer = ROWriterAnalyzer(db)
        results = await analyzer.analyze()
        analyzer.print_report()
        
        if output_json:
            # Save JSON report
            with open(output_json, "w") as f:
                json.dump(results, f, indent=2, default=str)
            print(f"\n📄 JSON report saved to: {output_json}")
        
        return results


# =============================================================================
# CLI
# =============================================================================

def main():
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Analyze ROWriter database structure for inventory sync"
    )
    parser.add_argument(
        "bak_file",
        help="Path to ROWriter .bak backup file"
    )
    parser.add_argument(
        "--output", "-o",
        help="Save JSON report to file"
    )
    parser.add_argument(
        "--server", "-s",
        default=os.environ.get("DB_SERVER", "sqlserver"),
        help="SQL Server hostname (default: sqlserver)"
    )
    parser.add_argument(
        "--password", "-p",
        default=os.environ.get("DB_PASSWORD", ""),
        help="SQL Server password (or set DB_PASSWORD env var)"
    )
    
    args = parser.parse_args()
    
    # Set environment variables
    if args.server:
        os.environ["DB_SERVER"] = args.server
    if args.password:
        os.environ["DB_PASSWORD"] = args.password
    
    if not os.environ.get("DB_PASSWORD"):
        print("Error: Database password required. Use --password or set DB_PASSWORD")
        sys.exit(1)
    
    # Run analysis
    try:
        asyncio.run(analyze_rowriter(args.bak_file, args.output))
    except FileNotFoundError as e:
        print(f"Error: {e}")
        sys.exit(1)
    except Exception as e:
        logger.exception(f"Analysis failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
