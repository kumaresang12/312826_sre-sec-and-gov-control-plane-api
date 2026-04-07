"""CSV Converter: Converts JSON to clean CSV format for S3 upload.
Complex fields are flattened to readable strings without escape characters.
"""

import csv
from io import StringIO
from typing import Any, Dict, List, Optional
import logging

logger = logging.getLogger(__name__)


def _format_value(value: Any, depth: int = 0) -> str:
    """Convert value to clean string format without escape characters."""
    # Prevent infinite recursion
    if depth > 10:
        return "..."
    
    # Handle None/null
    if value is None:
        return ""
    
    # Handle booleans
    if isinstance(value, bool):
        return str(value).lower()
    
    # Handle numbers
    if isinstance(value, (int, float)):
        return str(value)
    
    # Handle strings
    if isinstance(value, str):
        # Normalize newlines to prevent multi-line CSV rows
        clean_value = value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
        # Replace double quotes with single quotes to avoid CSV escaping
        clean_value = clean_value.replace('"', "'")
        return clean_value
    
    # Handle dictionaries/objects
    if isinstance(value, dict):
        if not value:  # Empty dict
            return "{}"
        
        items = []
        for k, v in value.items():
            formatted_val = _format_value(v, depth + 1)
            items.append(f"{k}:{formatted_val}")
        
        return "{" + ", ".join(items) + "}"
    
    # Handle lists/arrays
    if isinstance(value, (list, tuple)):
        if not value:  # Empty list
            return "[]"
        
        formatted_items = [_format_value(item, depth + 1) for item in value]
        return "[" + ", ".join(formatted_items) + "]"
    
    # Fallback for any other type
    return str(value)


def json_to_csv(
    data: List[Dict[str, Any]], 
    include_headers: bool = True,
    column_order: Optional[List[str]] = None
) -> str:
    """Convert JSON objects to CSV string for S3 upload. Complex fields are flattened to readable strings.
    Raises ValueError if data is empty or invalid.
    """
    # Validation
    if not isinstance(data, list):
        raise ValueError("Input data must be a list of dictionaries")
    
    if not data:
        raise ValueError("Input data cannot be empty")
    
    if not all(isinstance(item, dict) for item in data):
        raise ValueError("All items in data must be dictionaries")
    
    # Extract all unique keys across all objects
    all_keys = set()
    for item in data:
        all_keys.update(item.keys())
    
    # Determine column order
    if column_order:
        # Validate for duplicate column names
        if len(column_order) != len(set(column_order)):
            raise ValueError("column_order contains duplicate column names")
        
        # Validate that all specified columns exist
        missing_cols = set(column_order) - all_keys
        if missing_cols:
            logger.warning(f"Specified columns not found in data: {missing_cols}")
        
        # Use specified order, plus any additional columns found in data
        headers = column_order + sorted(all_keys - set(column_order))
    else:
        # Sort keys alphabetically for consistent output
        headers = sorted(all_keys)
    
    # Create CSV in memory
    output = StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)
    
    # Write headers
    if include_headers:
        writer.writerow(headers)
    
    # Write data rows
    for row_data in data:
        row = []
        for header in headers:
            value = row_data.get(header)
            formatted_value = _format_value(value)
            row.append(formatted_value)
        
        writer.writerow(row)
    
    # Get CSV content
    csv_content = output.getvalue()
    output.close()
    
    logger.info(f"Generated CSV with {len(data)} rows and {len(headers)} columns")
    
    return csv_content

