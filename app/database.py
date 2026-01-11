#!/usr/bin/env python3
"""
ROWriter Database Module

This module handles connections to ROWriter SQL Server databases stored
as .bak backup files. It provides functionality to:
- Restore .bak files to SQL Server databases
- Query inventory data
- Auto-discover table schemas
- Clean up (drop) databases when done

ROWriter is automotive shop management software that stores data in
SQL Server databases. Each store typically has its own .bak backup file.

Backup vs MDF Files:
    - .bak files are SQL Server backup files (compressed, portable)
    - .mdf files are live database files (must be detached first)
    - This module handles .bak files via RESTORE DATABASE command

Dependencies:
    - pyodbc: ODBC driver for Python
    - Microsoft ODBC Driver 18 for SQL Server

Example Usage:
    ```python
    async with ROWriterDB("/path/to/store.bak", config) as db:
        inventory = await db.get_inventory()
        for sku, qty in inventory.items():
            print(f"{sku}: {qty}")
    ```

Author: Your Company
Version: 2.0.0
"""

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import pyodbc

# Configure module logger
logger = logging.getLogger(__name__)


class DatabaseError(Exception):
    """
    Exception raised for database operation errors.
    
    Attributes:
        message: Error description
        sql_state: ODBC SQL state code if available
    """
    
    def __init__(self, message: str, sql_state: str = None):
        self.message = message
        self.sql_state = sql_state
        super().__init__(self.message)


class ConnectionError(DatabaseError):
    """Exception raised when database connection fails."""
    pass


class RestoreError(DatabaseError):
    """Exception raised when restoring .bak file fails."""
    pass


class ROWriterDB:
    """
    Async context manager for ROWriter database access via .bak files.
    
    This class handles the complete lifecycle of accessing a ROWriter
    database stored in a .bak backup file:
    
    1. Restore the .bak file to a new database
    2. Execute queries against the restored database
    3. Drop the database when done (cleanup)
    
    The class uses async context management to ensure proper cleanup
    even if errors occur during processing.
    
    Attributes:
        bak_path: Path to the .bak backup file
        db_name: Generated database name (from filename)
        
    Configuration:
        The config dict should contain:
        - server: SQL Server hostname (default: localhost)
        - username: SQL auth username (default: sa)
        - password: SQL auth password (required)
        - inventory_table: Table name for inventory (default: Inventory)
        - sku_column: Column containing SKU/part number
        - quantity_column: Column containing quantity
        - keep_database: If True, don't drop database after use (default: False)
        
    Example:
        ```python
        config = {
            "server": "localhost",
            "username": "sa",
            "password": "YourPassword",
            "inventory_table": "Inventory",
            "sku_column": "PartNumber",
            "quantity_column": "QtyOnHand"
        }
        
        async with ROWriterDB("/data/store.bak", config) as db:
            inventory = await db.get_inventory()
        ```
    """
    
    # Default configuration values
    DEFAULT_SERVER = "localhost"
    DEFAULT_USERNAME = "sa"
    DEFAULT_TABLE = "Inventory"
    DEFAULT_SKU_COLUMN = "PartNumber"
    DEFAULT_QTY_COLUMN = "QtyOnHand"
    
    # SQL Server data directory (inside Docker container)
    SQL_DATA_DIR = "/var/opt/mssql/data"
    
    def __init__(self, bak_path: str | Path, config: dict = None):
        """
        Initialize the ROWriter database handler.
        
        Args:
            bak_path: Full path to the .bak backup file
            config: Database configuration dictionary
            
        Raises:
            FileNotFoundError: If the .bak file doesn't exist
            ValueError: If required config is missing
        """
        self.bak_path = Path(bak_path)
        self.config = config or {}
        
        # Validate backup file exists
        if not self.bak_path.exists():
            raise FileNotFoundError(f"Backup file not found: {self.bak_path}")
        
        # Validate it's a .bak file
        if self.bak_path.suffix.lower() != '.bak':
            logger.warning(f"File doesn't have .bak extension: {self.bak_path}")
        
        # Generate database name from filename (remove extension, sanitize)
        self.db_name = self._sanitize_db_name(self.bak_path.stem)
        
        # Connection will be set on restore
        self._master_conn: pyodbc.Connection | None = None
        self._restored = False
        
        # Extract config with defaults
        self._server = self.config.get("server", os.environ.get("DB_SERVER", self.DEFAULT_SERVER))
        self._username = self.config.get("username", os.environ.get("DB_USERNAME", self.DEFAULT_USERNAME))
        self._password = self.config.get("password", os.environ.get("DB_PASSWORD", ""))
        
        if not self._password:
            raise ValueError("Database password is required (set DB_PASSWORD or config.password)")
        
        # Table/column names
        self._inventory_table = self.config.get("inventory_table", self.DEFAULT_TABLE)
        self._sku_column = self.config.get("sku_column", self.DEFAULT_SKU_COLUMN)
        self._qty_column = self.config.get("quantity_column", self.DEFAULT_QTY_COLUMN)
        
        # Cleanup option
        self._keep_database = self.config.get("keep_database", False)
        
        logger.debug(f"Initialized ROWriterDB for {self.bak_path}")
    
    def _sanitize_db_name(self, name: str) -> str:
        """
        Sanitize a database name for SQL Server.
        
        SQL Server database names have restrictions on characters.
        This method ensures the name is safe to use.
        
        Args:
            name: Raw database name
            
        Returns:
            Sanitized name safe for SQL Server
        """
        # Remove unsafe characters, keep alphanumeric and underscore
        sanitized = re.sub(r'[^a-zA-Z0-9_]', '_', name)
        
        # Ensure it doesn't start with a number
        if sanitized and sanitized[0].isdigit():
            sanitized = f"db_{sanitized}"
        
        # Add prefix to avoid conflicts with system databases
        sanitized = f"rowriter_{sanitized}"
        
        # Limit length (SQL Server max is 128)
        return sanitized[:100]
    
    def _get_connection_string(self, database: str = "master") -> str:
        """
        Build ODBC connection string.
        
        Args:
            database: Database name to connect to
            
        Returns:
            ODBC connection string
        """
        return (
            f"DRIVER={{ODBC Driver 18 for SQL Server}};"
            f"SERVER={self._server};"
            f"DATABASE={database};"
            f"UID={self._username};"
            f"PWD={self._password};"
            f"TrustServerCertificate=yes;"
            f"Connection Timeout=30;"
        )
    
    # =========================================================================
    # Context Manager Protocol
    # =========================================================================
    
    async def __aenter__(self) -> "ROWriterDB":
        """
        Async context manager entry.
        
        Restores the BAK file and prepares for queries.
        
        Returns:
            Self for use in 'async with' statement
            
        Raises:
            RestoreError: If database restore fails
        """
        await self.restore()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """
        Async context manager exit.
        
        Ensures database is dropped and connections closed,
        even if an error occurred during processing.
        """
        await self.cleanup()
    
    # =========================================================================
    # Database Restore
    # =========================================================================
    
    async def restore(self) -> None:
        """
        Restore the BAK file to a SQL Server database.
        
        This creates a new database from the backup file. If a database
        with the same name already exists, it will be dropped first.
        
        The restore process:
        1. Connect to master database
        2. Get logical file names from the backup
        3. Drop existing database if present
        4. Restore with MOVE to SQL Server data directory
        
        Raises:
            RestoreError: If restore fails
            ConnectionError: If cannot connect to SQL Server
        """
        if self._restored:
            logger.warning(f"Database {self.db_name} already restored")
            return
        
        logger.info(f"Restoring database from: {self.bak_path}")
        logger.info(f"Database name: {self.db_name}")
        
        loop = asyncio.get_event_loop()
        
        try:
            # Connect to master database for admin operations
            conn_str = self._get_connection_string("master")
            self._master_conn = await loop.run_in_executor(
                None, lambda: pyodbc.connect(conn_str, autocommit=True)
            )
            
            cursor = self._master_conn.cursor()
            
            # Step 1: Get logical file names from the backup
            logger.debug("Reading backup file list...")
            filelist_sql = f"RESTORE FILELISTONLY FROM DISK = '{self.bak_path}'"
            
            await loop.run_in_executor(None, cursor.execute, filelist_sql)
            files = await loop.run_in_executor(None, cursor.fetchall)
            
            if not files:
                raise RestoreError(f"Could not read file list from backup: {self.bak_path}")
            
            # Parse logical names and types
            logical_files = []
            for row in files:
                logical_name = row[0]  # LogicalName
                physical_name = row[1]  # PhysicalName
                file_type = row[2]  # Type: 'D' for data, 'L' for log
                
                logical_files.append({
                    "logical_name": logical_name,
                    "original_path": physical_name,
                    "type": file_type
                })
                logger.debug(f"  Found file: {logical_name} ({file_type})")
            
            # Step 2: Drop existing database if it exists
            logger.debug(f"Checking for existing database: {self.db_name}")
            
            check_sql = f"""
                IF EXISTS (SELECT name FROM sys.databases WHERE name = '{self.db_name}')
                BEGIN
                    ALTER DATABASE [{self.db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
                    DROP DATABASE [{self.db_name}];
                END
            """
            await loop.run_in_executor(None, cursor.execute, check_sql)
            
            # Step 3: Build RESTORE command with MOVE clauses
            move_clauses = []
            for i, f in enumerate(logical_files):
                if f["type"] == "D":
                    # Data file - might be multiple
                    if i == 0:
                        new_path = f"{self.SQL_DATA_DIR}/{self.db_name}.mdf"
                    else:
                        new_path = f"{self.SQL_DATA_DIR}/{self.db_name}_{i}.ndf"
                else:
                    # Log file
                    new_path = f"{self.SQL_DATA_DIR}/{self.db_name}_log.ldf"
                
                move_clauses.append(
                    f"MOVE '{f['logical_name']}' TO '{new_path}'"
                )
            
            restore_sql = f"""
                RESTORE DATABASE [{self.db_name}]
                FROM DISK = '{self.bak_path}'
                WITH 
                    {', '.join(move_clauses)},
                    REPLACE,
                    RECOVERY
            """
            
            logger.info(f"Restoring database (this may take a moment)...")
            logger.debug(f"Restore SQL: {restore_sql}")
            
            await loop.run_in_executor(None, cursor.execute, restore_sql)
            
            # Wait for restore to complete
            await asyncio.sleep(1)
            
            self._restored = True
            logger.info(f"Successfully restored database: {self.db_name}")
            
        except pyodbc.Error as e:
            error_msg = str(e)
            logger.error(f"Failed to restore database: {error_msg}")
            raise RestoreError(f"Failed to restore {self.bak_path}: {error_msg}")
    
    async def cleanup(self) -> None:
        """
        Drop the restored database and close connections.
        
        This releases disk space used by the restored database.
        Safe to call even if database wasn't restored.
        
        If keep_database=True in config, the database is kept.
        """
        if not self._restored:
            if self._master_conn:
                self._master_conn.close()
            return
        
        if self._keep_database:
            logger.info(f"Keeping database: {self.db_name} (keep_database=True)")
            if self._master_conn:
                self._master_conn.close()
            return
        
        try:
            await self._drop_database()
        except Exception as e:
            logger.error(f"Error dropping database: {e}")
        finally:
            if self._master_conn:
                self._master_conn.close()
                self._master_conn = None
            self._restored = False
    
    async def _drop_database(self) -> None:
        """Internal method to drop the database."""
        if not self._master_conn:
            return
        
        logger.info(f"Dropping database: {self.db_name}")
        
        loop = asyncio.get_event_loop()
        cursor = self._master_conn.cursor()
        
        drop_sql = f"""
            IF EXISTS (SELECT name FROM sys.databases WHERE name = '{self.db_name}')
            BEGIN
                ALTER DATABASE [{self.db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
                DROP DATABASE [{self.db_name}];
            END
        """
        
        await loop.run_in_executor(None, cursor.execute, drop_sql)
        logger.info(f"Successfully dropped database: {self.db_name}")
    
    # =========================================================================
    # Query Methods
    # =========================================================================
    
    async def execute(self, sql: str, params: tuple = None) -> list[dict]:
        """
        Execute a SQL query and return results as dictionaries.
        
        Args:
            sql: SQL query string
            params: Optional query parameters
            
        Returns:
            List of row dictionaries
            
        Raises:
            DatabaseError: If query execution fails
        """
        if not self._restored:
            raise DatabaseError("Database not restored. Use 'async with' context manager.")
        
        logger.debug(f"Executing query: {sql[:100]}...")
        
        loop = asyncio.get_event_loop()
        
        try:
            # Connect to the restored database
            conn_str = self._get_connection_string(self.db_name)
            conn = await loop.run_in_executor(
                None, lambda: pyodbc.connect(conn_str)
            )
            
            cursor = conn.cursor()
            
            if params:
                await loop.run_in_executor(None, cursor.execute, sql, params)
            else:
                await loop.run_in_executor(None, cursor.execute, sql)
            
            # Get column names
            columns = [column[0] for column in cursor.description] if cursor.description else []
            
            # Fetch all rows as dictionaries
            rows = await loop.run_in_executor(None, cursor.fetchall)
            results = [dict(zip(columns, row)) for row in rows]
            
            conn.close()
            
            logger.debug(f"Query returned {len(results)} rows")
            return results
            
        except pyodbc.Error as e:
            raise DatabaseError(f"Query failed: {e}")
    
    async def get_inventory(self) -> dict[str, int]:
        """
        Get inventory quantities from the database.
        
        Queries the inventory table and returns a mapping of SKU to quantity.
        Only returns items with non-null SKUs and quantities.
        
        Returns:
            Dictionary mapping SKU (str) to quantity (int)
        """
        sql = f"""
            SELECT 
                [{self._sku_column}] as sku,
                [{self._qty_column}] as qty
            FROM [{self._inventory_table}]
            WHERE [{self._sku_column}] IS NOT NULL
              AND [{self._qty_column}] IS NOT NULL
        """
        
        rows = await self.execute(sql)
        
        # Build SKU -> quantity mapping
        inventory = {}
        for row in rows:
            sku = str(row["sku"]).strip()
            qty = int(row["qty"]) if row["qty"] is not None else 0
            
            if sku:  # Skip empty SKUs
                inventory[sku] = qty
        
        logger.info(f"Retrieved {len(inventory)} inventory items")
        return inventory
    
    async def get_inventory_for_skus(self, skus: list[str]) -> dict[str, int]:
        """
        Get inventory for specific SKUs only.
        
        More efficient than get_inventory() when you only need a subset
        of items (e.g., items that exist in Sortly).
        
        Args:
            skus: List of SKUs to look up
            
        Returns:
            Dictionary mapping SKU to quantity
        """
        if not skus:
            return {}
        
        # Build parameterized query with placeholders
        placeholders = ",".join("?" * len(skus))
        sql = f"""
            SELECT 
                [{self._sku_column}] as sku,
                [{self._qty_column}] as qty
            FROM [{self._inventory_table}]
            WHERE [{self._sku_column}] IN ({placeholders})
        """
        
        loop = asyncio.get_event_loop()
        
        try:
            conn_str = self._get_connection_string(self.db_name)
            conn = await loop.run_in_executor(
                None, lambda: pyodbc.connect(conn_str)
            )
            
            cursor = conn.cursor()
            await loop.run_in_executor(None, cursor.execute, sql, skus)
            
            rows = await loop.run_in_executor(None, cursor.fetchall)
            conn.close()
            
            inventory = {}
            for row in rows:
                sku = str(row[0]).strip()
                qty = int(row[1]) if row[1] is not None else 0
                if sku:
                    inventory[sku] = qty
            
            logger.debug(f"Found {len(inventory)} of {len(skus)} requested SKUs")
            return inventory
            
        except pyodbc.Error as e:
            raise DatabaseError(f"Query failed: {e}")
    
    # =========================================================================
    # Schema Discovery
    # =========================================================================
    
    async def discover_schema(self) -> dict[str, list[dict]]:
        """Discover all tables and their columns in the database."""
        sql = """
            SELECT 
                t.TABLE_NAME,
                c.COLUMN_NAME,
                c.DATA_TYPE,
                c.IS_NULLABLE
            FROM INFORMATION_SCHEMA.TABLES t
            JOIN INFORMATION_SCHEMA.COLUMNS c 
                ON t.TABLE_NAME = c.TABLE_NAME
            WHERE t.TABLE_TYPE = 'BASE TABLE'
            ORDER BY t.TABLE_NAME, c.ORDINAL_POSITION
        """
        
        rows = await self.execute(sql)
        
        schema = {}
        for row in rows:
            table = row["TABLE_NAME"]
            if table not in schema:
                schema[table] = []
            
            schema[table].append({
                "name": row["COLUMN_NAME"],
                "type": row["DATA_TYPE"],
                "nullable": row["IS_NULLABLE"] == "YES",
            })
        
        return schema
    
    async def find_inventory_table(self) -> tuple[str, str, str] | None:
        """Attempt to auto-detect the inventory table and columns."""
        schema = await self.discover_schema()
        
        table_patterns = ["inventory", "parts", "stock", "item", "product"]
        sku_patterns = ["partnumber", "sku", "partno", "itemno", "part_number", "part_no", "itemcode"]
        qty_patterns = ["qtyonhand", "quantity", "qty", "stock", "onhand", "qty_on_hand", "quantityonhand"]
        
        for table_name, columns in schema.items():
            table_lower = table_name.lower()
            
            if not any(p in table_lower for p in table_patterns):
                continue
            
            col_names = {c["name"].lower(): c["name"] for c in columns}
            
            sku_col = None
            for pattern in sku_patterns:
                for col_lower, col_actual in col_names.items():
                    if pattern in col_lower:
                        sku_col = col_actual
                        break
                if sku_col:
                    break
            
            qty_col = None
            for pattern in qty_patterns:
                for col_lower, col_actual in col_names.items():
                    if pattern in col_lower:
                        qty_col = col_actual
                        break
                if qty_col:
                    break
            
            if sku_col and qty_col:
                logger.info(f"Found inventory table: {table_name} ({sku_col}, {qty_col})")
                return (table_name, sku_col, qty_col)
        
        logger.warning("Could not auto-detect inventory table")
        return None
    
    async def list_tables(self) -> list[str]:
        """Get a simple list of all table names."""
        sql = """
            SELECT TABLE_NAME 
            FROM INFORMATION_SCHEMA.TABLES 
            WHERE TABLE_TYPE = 'BASE TABLE'
            ORDER BY TABLE_NAME
        """
        rows = await self.execute(sql)
        return [row["TABLE_NAME"] for row in rows]
    
    async def get_inventory_multi_table(
        self, 
        tables_config: list[dict]
    ) -> dict[str, int]:
        """
        Get inventory from multiple tables and combine results.
        
        This handles ROWriter's multi-table inventory structure where
        different product types may be stored in different tables
        (e.g., inv, invSnap, invtires).
        
        Args:
            tables_config: List of table configurations, each containing:
                - table: Table name
                - sku_column: Column containing SKU/part number
                - qty_column: Column containing quantity
                - filter: Optional SQL WHERE clause
                
        Returns:
            Combined dictionary mapping SKU to quantity.
            If same SKU appears in multiple tables, quantities are summed.
            
        Example:
            ```python
            config = [
                {"table": "inv", "sku_column": "PartNumber", "qty_column": "QtyOnHand"},
                {"table": "invtires", "sku_column": "PartNo", "qty_column": "Qty"},
            ]
            inventory = await db.get_inventory_multi_table(config)
            ```
        """
        combined_inventory = {}
        
        for table_cfg in tables_config:
            table = table_cfg.get("table")
            sku_col = table_cfg.get("sku_column")
            qty_col = table_cfg.get("qty_column")
            filter_clause = table_cfg.get("filter", "")
            
            if not all([table, sku_col, qty_col]):
                logger.warning(f"Incomplete table config, skipping: {table_cfg}")
                continue
            
            # Build query
            sql = f"""
                SELECT 
                    [{sku_col}] as sku,
                    [{qty_col}] as qty
                FROM [{table}]
                WHERE [{sku_col}] IS NOT NULL
                  AND [{qty_col}] IS NOT NULL
            """
            
            if filter_clause:
                sql += f" AND ({filter_clause})"
            
            try:
                rows = await self.execute(sql)
                
                table_count = 0
                for row in rows:
                    sku = str(row["sku"]).strip()
                    qty = int(row["qty"]) if row["qty"] is not None else 0
                    
                    if sku:
                        # Sum quantities if SKU appears in multiple tables
                        combined_inventory[sku] = combined_inventory.get(sku, 0) + qty
                        table_count += 1
                
                logger.info(f"Retrieved {table_count} items from {table}")
                
            except Exception as e:
                logger.error(f"Error querying table {table}: {e}")
        
        logger.info(f"Combined inventory: {len(combined_inventory)} unique SKUs")
        return combined_inventory
    
    async def get_inventory_for_skus_multi_table(
        self,
        skus: list[str],
        tables_config: list[dict]
    ) -> dict[str, int]:
        """
        Get inventory for specific SKUs from multiple tables.
        
        More efficient version that only queries for SKUs we need.
        
        Args:
            skus: List of SKUs to look up
            tables_config: List of table configurations (same as get_inventory_multi_table)
            
        Returns:
            Dictionary mapping SKU to combined quantity
        """
        if not skus:
            return {}
        
        combined_inventory = {}
        
        for table_cfg in tables_config:
            table = table_cfg.get("table")
            sku_col = table_cfg.get("sku_column")
            qty_col = table_cfg.get("qty_column")
            filter_clause = table_cfg.get("filter", "")
            
            if not all([table, sku_col, qty_col]):
                continue
            
            # Build parameterized query
            placeholders = ",".join("?" * len(skus))
            sql = f"""
                SELECT 
                    [{sku_col}] as sku,
                    [{qty_col}] as qty
                FROM [{table}]
                WHERE [{sku_col}] IN ({placeholders})
            """
            
            if filter_clause:
                sql += f" AND ({filter_clause})"
            
            try:
                loop = asyncio.get_event_loop()
                conn_str = self._get_connection_string(self.db_name)
                conn = await loop.run_in_executor(
                    None, lambda: pyodbc.connect(conn_str)
                )
                
                cursor = conn.cursor()
                await loop.run_in_executor(None, cursor.execute, sql, skus)
                rows = await loop.run_in_executor(None, cursor.fetchall)
                conn.close()
                
                for row in rows:
                    sku = str(row[0]).strip()
                    qty = int(row[1]) if row[1] is not None else 0
                    if sku:
                        combined_inventory[sku] = combined_inventory.get(sku, 0) + qty
                
            except Exception as e:
                logger.error(f"Error querying {table}: {e}")
        
        logger.debug(f"Found {len(combined_inventory)} of {len(skus)} requested SKUs")
        return combined_inventory


# =============================================================================
# Utility Functions
# =============================================================================

def test_connection(server: str, username: str, password: str) -> bool:
    """Test SQL Server connection."""
    conn_str = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={server};"
        f"DATABASE=master;"
        f"UID={username};"
        f"PWD={password};"
        f"TrustServerCertificate=yes;"
        f"Connection Timeout=10;"
    )
    
    try:
        conn = pyodbc.connect(conn_str, timeout=10)
        conn.close()
        return True
    except pyodbc.Error as e:
        logger.error(f"Connection test failed: {e}")
        return False


def get_backup_info(bak_path: str, server: str, username: str, password: str) -> dict:
    """Get information about a backup file without restoring it."""
    conn_str = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={server};"
        f"DATABASE=master;"
        f"UID={username};"
        f"PWD={password};"
        f"TrustServerCertificate=yes;"
    )
    
    conn = pyodbc.connect(conn_str, autocommit=True)
    cursor = conn.cursor()
    
    cursor.execute(f"RESTORE FILELISTONLY FROM DISK = '{bak_path}'")
    files = []
    for row in cursor.fetchall():
        files.append({
            "logical_name": row[0],
            "physical_name": row[1],
            "type": "Data" if row[2] == "D" else "Log",
            "size_mb": row[4] / (1024 * 1024) if row[4] else 0
        })
    
    cursor.execute(f"RESTORE HEADERONLY FROM DISK = '{bak_path}'")
    header = cursor.fetchone()
    
    conn.close()
    
    return {
        "database_name": header[0] if header else None,
        "backup_type": header[1] if header else None,
        "backup_date": header[3] if header else None,
        "files": files
    }


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python database.py <path_to_bak>")
        sys.exit(1)
    
    async def test():
        bak_path = sys.argv[1]
        config = {
            "server": os.environ.get("DB_SERVER", "localhost"),
            "username": os.environ.get("DB_USERNAME", "sa"),
            "password": os.environ.get("DB_PASSWORD", ""),
        }
        
        async with ROWriterDB(bak_path, config) as db:
            tables = await db.list_tables()
            print(f"\nFound {len(tables)} tables:")
            for table in tables[:10]:
                print(f"  - {table}")
            
            result = await db.find_inventory_table()
            if result:
                print(f"\nInventory: {result[0]} ({result[1]}, {result[2]})")
    
    asyncio.run(test())
