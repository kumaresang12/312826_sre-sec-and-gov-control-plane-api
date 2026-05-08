"""CSV Converter: Converts JSON to clean CSV format for S3 upload.
Complex fields are serialized as standard JSON for round-tripping.
"""

import csv
from io import StringIO
from typing import Any, Dict, List, Optional
import logging

logger = logging.getLogger(__name__)


def _format_value(value: Any, depth: int = 0) -> str:
    """Serialize value to string. Dicts/lists use JSON for round-tripping with json.loads().
    CSV writer handles quote escaping per RFC 4180 (no backslashes).
    """
    import json as _json
    
    if value is None:
        return ""
    
    if isinstance(value, (dict, list, tuple)):
        return _json.dumps(value, ensure_ascii=False)
    
    if isinstance(value, bool):
        return str(value).lower()
    
    if isinstance(value, (int, float)):
        return str(value)
    
    if isinstance(value, str):
        # Normalize embedded newlines so one event stays on one CSV row
        return value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    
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

