#!/usr/bin/env python3
"""
Sortly API Client Module

This module provides an async client for interacting with the Sortly REST API.
It handles authentication, rate limiting, pagination, and all CRUD operations
for items and folders.

Sortly API Documentation: https://sortlyapi.docs.apiary.io/

Rate Limits:
    - 1,000 requests per 15-minute window
    - The client automatically monitors and respects these limits

Example Usage:
    ```python
    async with SortlyClient(api_token="your_token") as client:
        # Get all items in a folder
        items = await client.get_items_in_folder(folder_id=12345)
        
        # Update item quantity
        await client.update_item(item_id=67890, quantity=100)
    ```

Author: Your Company
Version: 1.0.0
"""

import asyncio
import logging
from datetime import datetime
from typing import Any, AsyncIterator

import httpx

# Configure module logger
logger = logging.getLogger(__name__)


class SortlyAPIError(Exception):
    """
    Exception raised for Sortly API errors.
    
    Attributes:
        status_code: HTTP status code from the API response
        message: Error message describing what went wrong
        response: The full response object for debugging
    """
    
    def __init__(self, message: str, status_code: int = None, response: httpx.Response = None):
        self.message = message
        self.status_code = status_code
        self.response = response
        super().__init__(self.message)
    
    def __str__(self) -> str:
        if self.status_code:
            return f"SortlyAPIError ({self.status_code}): {self.message}"
        return f"SortlyAPIError: {self.message}"


class RateLimitExceeded(SortlyAPIError):
    """
    Exception raised when Sortly API rate limit is exceeded.
    
    The client handles this automatically by waiting, but this exception
    is raised if retries are exhausted.
    """
    pass


class SortlyClient:
    """
    Async client for the Sortly REST API.
    
    This client provides methods for managing inventory items and folders
    in Sortly. It automatically handles:
    - Authentication via API token
    - Rate limit monitoring and automatic throttling
    - Pagination for large result sets
    - Retry logic for transient failures
    
    Attributes:
        BASE_URL: The Sortly API base URL
        DEFAULT_PAGE_SIZE: Number of items per page (max 100)
        RATE_LIMIT_THRESHOLD: Pause when remaining requests fall below this
    
    Example:
        ```python
        async with SortlyClient(api_token="xxx") as client:
            folders = await client.get_all_folders()
            for folder in folders:
                print(f"{folder['name']}: {folder['id']}")
        ```
    """
    
    # API Configuration
    BASE_URL = "https://api.sortly.com/api/v1"
    DEFAULT_PAGE_SIZE = 100  # Maximum allowed by Sortly
    RATE_LIMIT_THRESHOLD = 10  # Pause when remaining requests below this
    
    def __init__(self, api_token: str, timeout: float = 30.0):
        """
        Initialize the Sortly API client.
        
        Args:
            api_token: Your Sortly API token. Get this from 
                      Settings → Public API in Sortly.
            timeout: Request timeout in seconds. Default is 30s.
        
        Raises:
            ValueError: If api_token is empty or None
        """
        if not api_token:
            raise ValueError("API token is required")
        
        self.api_token = api_token
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None
        
        # Rate limit tracking
        self._rate_limit_remaining: int | None = None
        self._rate_limit_reset: datetime | None = None
        
        # Request statistics
        self._request_count = 0
        self._last_request_time: datetime | None = None
    
    async def __aenter__(self) -> "SortlyClient":
        """Async context manager entry - creates HTTP client."""
        self._client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            headers={
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=self.timeout,
        )
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Async context manager exit - closes HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None
    
    # =========================================================================
    # Rate Limit Management
    # =========================================================================
    
    def _update_rate_limit_info(self, response: httpx.Response) -> None:
        """
        Update rate limit tracking from response headers.
        
        Sortly returns rate limit info in these headers:
        - X-RateLimit-Limit: Total requests allowed per window
        - X-RateLimit-Remaining: Requests remaining in current window
        - X-RateLimit-Reset: Unix timestamp when window resets
        
        Args:
            response: The HTTP response containing rate limit headers
        """
        try:
            remaining = response.headers.get("X-RateLimit-Remaining")
            reset = response.headers.get("X-RateLimit-Reset")
            
            if remaining is not None:
                self._rate_limit_remaining = int(remaining)
                logger.debug(f"Rate limit remaining: {self._rate_limit_remaining}")
            
            if reset is not None:
                self._rate_limit_reset = datetime.fromtimestamp(int(reset))
                
        except (ValueError, TypeError) as e:
            logger.warning(f"Could not parse rate limit headers: {e}")
    
    async def _wait_for_rate_limit(self) -> None:
        """
        Wait if we're approaching the rate limit.
        
        This method checks the remaining request count and pauses execution
        if we're getting close to the limit. This proactive approach prevents
        hitting 429 errors.
        """
        if self._rate_limit_remaining is None:
            return  # No rate limit info yet
        
        if self._rate_limit_remaining < self.RATE_LIMIT_THRESHOLD:
            if self._rate_limit_reset:
                wait_seconds = (self._rate_limit_reset - datetime.now()).total_seconds()
                
                if wait_seconds > 0:
                    # Add small buffer to ensure window has reset
                    wait_seconds = min(wait_seconds + 2, 900)  # Max 15 min
                    logger.warning(
                        f"Rate limit nearly exhausted ({self._rate_limit_remaining} remaining). "
                        f"Waiting {wait_seconds:.0f} seconds..."
                    )
                    await asyncio.sleep(wait_seconds)
                    
                    # Reset tracking after wait
                    self._rate_limit_remaining = None
                    self._rate_limit_reset = None
    
    # =========================================================================
    # HTTP Request Methods
    # =========================================================================
    
    async def _request(
        self,
        method: str,
        endpoint: str,
        params: dict = None,
        json_data: dict = None,
        retry_count: int = 3,
    ) -> dict:
        """
        Make an HTTP request to the Sortly API.
        
        This method handles:
        - Rate limit checking before requests
        - Rate limit header parsing after requests
        - Automatic retry on transient failures
        - Error handling and exception raising
        
        Args:
            method: HTTP method (GET, POST, PUT, DELETE)
            endpoint: API endpoint path (e.g., "/items")
            params: URL query parameters
            json_data: JSON body for POST/PUT requests
            retry_count: Number of retries on failure
        
        Returns:
            Parsed JSON response as a dictionary
        
        Raises:
            SortlyAPIError: For API errors (4xx, 5xx responses)
            RateLimitExceeded: When rate limit hit and retries exhausted
        """
        if not self._client:
            raise RuntimeError("Client not initialized. Use 'async with' context manager.")
        
        # Check rate limit before making request
        await self._wait_for_rate_limit()
        
        for attempt in range(retry_count):
            try:
                # Make the request
                response = await self._client.request(
                    method=method,
                    url=endpoint,
                    params=params,
                    json=json_data,
                )
                
                # Update rate limit tracking
                self._update_rate_limit_info(response)
                self._request_count += 1
                self._last_request_time = datetime.now()
                
                # Handle rate limit response
                if response.status_code == 429:
                    retry_after = int(response.headers.get("Retry-After", 60))
                    logger.warning(f"Rate limited. Waiting {retry_after}s before retry...")
                    await asyncio.sleep(retry_after)
                    continue
                
                # Raise for other errors
                if response.status_code >= 400:
                    error_msg = f"API request failed: {response.text}"
                    raise SortlyAPIError(error_msg, response.status_code, response)
                
                # Parse and return JSON response
                return response.json()
                
            except httpx.TimeoutException:
                logger.warning(f"Request timeout (attempt {attempt + 1}/{retry_count})")
                if attempt == retry_count - 1:
                    raise SortlyAPIError("Request timed out after all retries")
                await asyncio.sleep(2 ** attempt)  # Exponential backoff
                
            except httpx.RequestError as e:
                logger.warning(f"Request error: {e} (attempt {attempt + 1}/{retry_count})")
                if attempt == retry_count - 1:
                    raise SortlyAPIError(f"Request failed: {e}")
                await asyncio.sleep(2 ** attempt)
        
        raise SortlyAPIError("Request failed after all retries")
    
    async def _get(self, endpoint: str, params: dict = None) -> dict:
        """Make a GET request."""
        return await self._request("GET", endpoint, params=params)
    
    async def _post(self, endpoint: str, data: dict) -> dict:
        """Make a POST request."""
        return await self._request("POST", endpoint, json_data=data)
    
    async def _put(self, endpoint: str, data: dict) -> dict:
        """Make a PUT request."""
        return await self._request("PUT", endpoint, json_data=data)
    
    async def _delete(self, endpoint: str) -> dict:
        """Make a DELETE request."""
        return await self._request("DELETE", endpoint)
    
    # =========================================================================
    # Folder Operations
    # =========================================================================
    
    async def get_all_folders(self) -> list[dict]:
        """
        Get all folders from Sortly.
        
        Returns a flat list of all folders. Use build_folder_tree() to
        create a hierarchical structure.
        
        Returns:
            List of folder dictionaries, each containing:
            - id: Folder ID (use this for API calls)
            - name: Folder display name
            - parent_id: Parent folder ID (None for root)
            
        Example:
            ```python
            folders = await client.get_all_folders()
            for folder in folders:
                print(f"{folder['name']} (ID: {folder['id']})")
            ```
        """
        logger.debug("Fetching all folders")
        response = await self._get("/folders")
        folders = response.get("data", [])
        logger.info(f"Retrieved {len(folders)} folders")
        return folders
    
    async def get_folder(self, folder_id: int) -> dict:
        """
        Get a specific folder by ID.
        
        Args:
            folder_id: The folder's unique identifier
            
        Returns:
            Folder dictionary with id, name, parent_id, etc.
        """
        response = await self._get(f"/folders/{folder_id}")
        return response.get("data", {})
    
    # =========================================================================
    # Item Operations
    # =========================================================================
    
    async def get_items_paginated(
        self,
        folder_id: int = None,
        page: int = 1,
        per_page: int = None,
        include_nested: bool = True,
    ) -> dict:
        """
        Get a single page of items.
        
        For most use cases, prefer get_items_in_folder() which handles
        pagination automatically.
        
        Args:
            folder_id: Filter to items in this folder (None for all)
            page: Page number (1-indexed)
            per_page: Items per page (max 100)
            include_nested: Include items in subfolders
            
        Returns:
            API response with 'data' (items) and pagination metadata
        """
        params = {
            "page": page,
            "per_page": per_page or self.DEFAULT_PAGE_SIZE,
        }
        
        if folder_id:
            params["folder_id"] = folder_id
            if include_nested:
                params["include"] = "nested"
        
        return await self._get("/items", params=params)
    
    async def get_items_in_folder(
        self,
        folder_id: int,
        include_nested: bool = True,
    ) -> list[dict]:
        """
        Get all items in a folder, handling pagination automatically.
        
        This method fetches all pages of results and returns a complete
        list of items. It's safe to use with large folders.
        
        Args:
            folder_id: The folder ID to fetch items from
            include_nested: If True, include items in subfolders
            
        Returns:
            List of all items in the folder
            
        Example:
            ```python
            items = await client.get_items_in_folder(folder_id=12345)
            for item in items:
                print(f"{item['name']}: {item['quantity']}")
            ```
        """
        all_items = []
        page = 1
        
        logger.debug(f"Fetching items from folder {folder_id}")
        
        while True:
            response = await self.get_items_paginated(
                folder_id=folder_id,
                page=page,
                include_nested=include_nested,
            )
            
            items = response.get("data", [])
            all_items.extend(items)
            
            # Check if more pages exist
            meta = response.get("meta", {})
            total_pages = meta.get("last_page", 1)
            
            logger.debug(f"Fetched page {page}/{total_pages}, got {len(items)} items")
            
            if page >= total_pages:
                break
            
            page += 1
        
        logger.info(f"Retrieved {len(all_items)} total items from folder {folder_id}")
        return all_items
    
    async def get_all_items(self) -> AsyncIterator[dict]:
        """
        Iterate over all items in the account.
        
        This is a generator that yields items one at a time, handling
        pagination automatically. Useful for processing large inventories
        without loading everything into memory.
        
        Yields:
            Individual item dictionaries
            
        Example:
            ```python
            async for item in client.get_all_items():
                process(item)
            ```
        """
        page = 1
        
        while True:
            response = await self.get_items_paginated(page=page)
            items = response.get("data", [])
            
            for item in items:
                yield item
            
            meta = response.get("meta", {})
            if page >= meta.get("last_page", 1):
                break
            
            page += 1
    
    async def get_item(self, item_id: int) -> dict:
        """
        Get a specific item by ID.
        
        Args:
            item_id: The item's unique identifier
            
        Returns:
            Item dictionary with all fields
        """
        response = await self._get(f"/items/{item_id}")
        return response.get("data", {})
    
    async def update_item(self, item_id: int, **fields) -> dict:
        """
        Update an item's fields.
        
        Only the fields you specify will be updated. Common fields:
        - quantity: Stock quantity (integer)
        - price: Item price (decimal)
        - name: Item name
        - notes: Item notes/description
        
        Args:
            item_id: The item's unique identifier
            **fields: Fields to update as keyword arguments
            
        Returns:
            Updated item dictionary
            
        Example:
            ```python
            # Update quantity
            await client.update_item(item_id=67890, quantity=100)
            
            # Update multiple fields
            await client.update_item(
                item_id=67890,
                quantity=100,
                price=29.99,
                notes="Updated stock"
            )
            ```
        """
        if not fields:
            raise ValueError("At least one field must be provided to update")
        
        logger.debug(f"Updating item {item_id}: {fields}")
        response = await self._put(f"/items/{item_id}", fields)
        return response.get("data", {})
    
    async def update_quantity(self, item_id: int, quantity: int) -> dict:
        """
        Update an item's quantity.
        
        Convenience method for the most common update operation.
        
        Args:
            item_id: The item's unique identifier
            quantity: New quantity value
            
        Returns:
            Updated item dictionary
        """
        return await self.update_item(item_id, quantity=quantity)
    
    async def create_item(
        self,
        name: str,
        folder_id: int = None,
        quantity: int = 0,
        **fields,
    ) -> dict:
        """
        Create a new item.
        
        Args:
            name: Item name (required)
            folder_id: Folder to place item in (None for root)
            quantity: Initial quantity
            **fields: Additional fields (price, notes, sid, etc.)
            
        Returns:
            Created item dictionary
        """
        data = {
            "name": name,
            "quantity": quantity,
            **fields,
        }
        
        if folder_id:
            data["folder_id"] = folder_id
        
        logger.debug(f"Creating item: {name}")
        response = await self._post("/items", data)
        return response.get("data", {})
    
    async def delete_item(self, item_id: int) -> bool:
        """
        Delete an item.
        
        Args:
            item_id: The item's unique identifier
            
        Returns:
            True if deletion was successful
        """
        logger.debug(f"Deleting item {item_id}")
        await self._delete(f"/items/{item_id}")
        return True
    
    # =========================================================================
    # Utility Methods
    # =========================================================================
    
    @property
    def request_count(self) -> int:
        """Total number of API requests made by this client instance."""
        return self._request_count
    
    @property
    def rate_limit_remaining(self) -> int | None:
        """Number of requests remaining in current rate limit window."""
        return self._rate_limit_remaining
    
    def get_stats(self) -> dict:
        """
        Get client statistics.
        
        Returns:
            Dictionary with request_count, rate_limit_remaining, etc.
        """
        return {
            "request_count": self._request_count,
            "rate_limit_remaining": self._rate_limit_remaining,
            "rate_limit_reset": self._rate_limit_reset.isoformat() if self._rate_limit_reset else None,
            "last_request": self._last_request_time.isoformat() if self._last_request_time else None,
        }


# =============================================================================
# Helper Functions
# =============================================================================

def extract_sku(item: dict) -> str | None:
    """
    Extract SKU from a Sortly item.
    
    Sortly items can store SKU in multiple places:
    1. The 'sid' field (Sortly's built-in ID field)
    2. A custom attribute named 'SKU', 'sku', 'Part Number', etc.
    3. Embedded in the item name
    
    This function checks all common locations.
    
    Args:
        item: Sortly item dictionary
        
    Returns:
        SKU string if found, None otherwise
    """
    # Check sid field first (most common)
    if item.get("sid"):
        return str(item["sid"]).strip()
    
    # Check custom attributes
    custom_attrs = item.get("custom_attribute_values", [])
    sku_field_names = ["sku", "SKU", "Sku", "part_number", "Part Number", "PartNumber"]
    
    for attr in custom_attrs:
        attr_name = attr.get("custom_attribute_name", "")
        if attr_name in sku_field_names:
            value = attr.get("value")
            if value:
                return str(value).strip()
    
    # Check if SKU is in the name (pattern: "SKU: 12345" or "[12345]")
    name = item.get("name", "")
    
    import re
    
    # Pattern: "SKU: 12345" or "SKU:12345"
    match = re.search(r"SKU:\s*(\S+)", name, re.IGNORECASE)
    if match:
        return match.group(1)
    
    # Pattern: "[12345]" at end of name
    match = re.search(r"\[([^\]]+)\]$", name)
    if match:
        return match.group(1)
    
    return None


def build_folder_tree(folders: list[dict]) -> dict:
    """
    Build a hierarchical tree from a flat list of folders.
    
    Args:
        folders: List of folder dictionaries from get_all_folders()
        
    Returns:
        Nested dictionary representing folder hierarchy
        
    Example:
        ```python
        folders = await client.get_all_folders()
        tree = build_folder_tree(folders)
        # tree = {
        #     "id": None,
        #     "name": "Root",
        #     "children": [
        #         {"id": 1, "name": "Central Jersey", "children": [...]},
        #         ...
        #     ]
        # }
        ```
    """
    # Create lookup by ID
    by_id = {f["id"]: {**f, "children": []} for f in folders}
    
    # Build tree
    root = {"id": None, "name": "Root", "children": []}
    
    for folder in folders:
        parent_id = folder.get("parent_id")
        folder_node = by_id[folder["id"]]
        
        if parent_id and parent_id in by_id:
            by_id[parent_id]["children"].append(folder_node)
        else:
            root["children"].append(folder_node)
    
    return root


# =============================================================================
# Module Testing
# =============================================================================

if __name__ == "__main__":
    """Quick test when running this file directly."""
    import os
    
    async def test():
        token = os.environ.get("SORTLY_API_TOKEN")
        if not token:
            print("Set SORTLY_API_TOKEN environment variable")
            return
        
        async with SortlyClient(token) as client:
            folders = await client.get_all_folders()
            print(f"Found {len(folders)} folders")
            
            for folder in folders[:5]:
                print(f"  - {folder['name']} (ID: {folder['id']})")
    
    asyncio.run(test())
