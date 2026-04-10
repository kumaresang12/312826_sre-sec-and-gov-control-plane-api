"""Unit tests for CSV converter: JSON to CSV conversion with JSON serialization for complex fields."""

import pytest
from utils.csv_converter import json_to_csv, _format_value


class TestFormatValue:
    """Tests for the _format_value helper function."""
    
    def test_format_none_returns_empty_string(self):
        assert _format_value(None) == ""
    
    def test_format_boolean_true_returns_lowercase(self):
        assert _format_value(True) == "true"
    
    def test_format_boolean_false_returns_lowercase(self):
        assert _format_value(False) == "false"
    
    def test_format_integer_returns_string(self):
        assert _format_value(42) == "42"
    
    def test_format_float_returns_string(self):
        assert _format_value(3.14) == "3.14"
    
    def test_format_simple_string_returns_unchanged(self):
        assert _format_value("hello") == "hello"
    
    def test_format_string_with_comma_preserves_content(self):
        result = _format_value("hello, world")
        assert result == "hello, world"
    
    def test_format_string_with_quotes_preserves_quotes(self):
        """Strings keep original quotes (CSV writer handles escaping)."""
        result = _format_value('He said "hello"')
        assert result == 'He said "hello"'
    
    def test_format_string_with_newline_normalizes_to_space(self):
        """Test that newlines are normalized to prevent multi-line CSV rows."""
        result = _format_value("Line 1\nLine 2")
        assert result == "Line 1 Line 2"
        assert "\n" not in result
    
    def test_format_string_with_carriage_return_normalizes_to_space(self):
        """Test that carriage returns are normalized."""
        result = _format_value("Line 1\r\nLine 2\rLine 3")
        assert result == "Line 1 Line 2 Line 3"
        assert "\r" not in result
        assert "\n" not in result
    
    def test_format_empty_dict_returns_empty_braces(self):
        assert _format_value({}) == "{}"
    
    def test_format_simple_dict_returns_json_format(self):
        """Dicts are serialized as JSON."""
        result = _format_value({"age": 30, "role": "admin"})
        import json
        parsed = json.loads(result)
        assert parsed == {"age": 30, "role": "admin"}
    
    def test_format_nested_dict_returns_json_format(self):
        """Nested dicts are serialized as JSON."""
        data = {"user": {"name": "John", "age": 30}}
        result = _format_value(data)
        import json
        parsed = json.loads(result)
        assert parsed == data
    
    def test_format_empty_list_returns_empty_brackets(self):
        assert _format_value([]) == "[]"
    
    def test_format_simple_list_returns_json_format(self):
        """Lists are serialized as JSON."""
        result = _format_value(["a", "b", "c"])
        assert result == '["a", "b", "c"]'
    
    def test_format_list_of_numbers_returns_readable_format(self):
        result = _format_value([1, 2, 3])
        assert result == "[1, 2, 3]"
    
    def test_format_list_of_dicts_returns_json_format(self):
        """Lists of dicts are serialized as JSON."""
        data = [{"id": 1}, {"id": 2}]
        result = _format_value(data)
        import json
        parsed = json.loads(result)
        assert parsed == data
    
    def test_format_mixed_types_in_list(self):
        """Mixed type lists are serialized as JSON."""
        data = ["text", 42, True, None]
        result = _format_value(data)
        assert result == '["text", 42, true, null]'
    
    def test_format_deeply_nested_structure(self):
        """Deeply nested structures are serialized as JSON."""
        data = {
            "level1": {
                "level2": {
                    "level3": ["a", "b"]
                }
            }
        }
        result = _format_value(data)
        import json
        parsed = json.loads(result)
        assert parsed == data
    
    def test_format_handles_deeply_nested_json(self):
        """JSON serialization handles arbitrary nesting depth."""
        deep_dict = {
            "a": {
                "b": {
                    "c": {
                        "d": {
                            "e": {
                                "f": {
                                    "g": {
                                        "h": {
                                            "i": {
                                                "j": {
                                                    "k": "too deep"
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        result = _format_value(deep_dict)
        import json
        parsed = json.loads(result)
        assert parsed["a"]["b"]["c"]["d"]["e"]["f"]["g"]["h"]["i"]["j"]["k"] == "too deep"


class TestJsonToCsv:
    """Tests for the main json_to_csv function."""
    
    def test_simple_data_converts_correctly(self):
        data = [
            {"id": 1, "name": "Alice", "age": 30},
            {"id": 2, "name": "Bob", "age": 25}
        ]
        result = json_to_csv(data)
        
        lines = result.strip().split('\n')
        assert len(lines) == 3  # Header + 2 rows
        assert lines[0].strip() == "age,id,name"  # Sorted alphabetically
        assert lines[1].strip() == "30,1,Alice"
        assert lines[2].strip() == "25,2,Bob"
    
    def test_data_with_complex_fields(self):
        data = [
            {
                "id": 1,
                "user": "John",
                "details": {"age": 30, "role": "admin"},
                "tags": ["a", "b"]
            }
        ]
        result = json_to_csv(data)
        
        lines = result.strip().split('\n')
        assert len(lines) == 2  # Header + 1 row
        
        # Check that complex fields are JSON formatted
        row = lines[1]
        assert "{" in row and "}" in row  # Contains object
        assert "[" in row and "]" in row  # Contains array
        # JSON format uses double quotes
        assert '"age"' in row or "'age'" in row
        assert '"a"' in row or "'a'" in row
    
    def test_missing_fields_in_some_rows(self):
        data = [
            {"id": 1, "name": "Alice", "email": "alice@example.com"},
            {"id": 2, "name": "Bob"},  # Missing email
            {"id": 3, "email": "charlie@example.com"}  # Missing name
        ]
        result = json_to_csv(data)
        
        lines = result.strip().split('\n')
        assert len(lines) == 4  # Header + 3 rows
        
        # All columns should be present in header
        header = lines[0]
        assert "id" in header
        assert "name" in header
        assert "email" in header
    
    def test_without_headers(self):
        data = [{"id": 1, "name": "Alice"}]
        result = json_to_csv(data, include_headers=False)
        
        lines = result.strip().split('\n')
        assert len(lines) == 1  # Only data row
        assert "id,name" not in result  # No header
    
    def test_custom_column_order(self):
        data = [{"name": "Alice", "id": 1, "age": 30}]
        result = json_to_csv(data, column_order=["id", "name", "age"])
        
        lines = result.strip().split('\n')
        assert lines[0].strip() == "id,name,age"  # Custom order
        assert lines[1].strip() == "1,Alice,30"
    
    def test_custom_column_order_with_missing_columns(self):
        data = [{"name": "Alice", "id": 1, "age": 30, "email": "alice@test.com"}]
        result = json_to_csv(data, column_order=["id", "name"])
        
        lines = result.strip().split('\n')
        # Should include specified columns first, then remaining ones
        assert lines[0].startswith("id,name")
        assert "age" in lines[0]
        assert "email" in lines[0]
    
    def test_custom_column_order_logs_warning_for_missing_columns(self, caplog):
        """Should log warning when specified columns don't exist in data."""
        import logging
        caplog.set_level(logging.WARNING)
        
        data = [{"id": 1, "name": "Alice"}]
        # Request columns that don't exist in data
        json_to_csv(data, column_order=["id", "name", "nonexistent_column"])
        
        # Check warning was logged
        assert "Specified columns not found in data" in caplog.text
        assert "nonexistent_column" in caplog.text
    
    def test_empty_data_raises_value_error(self):
        with pytest.raises(ValueError, match="Input data cannot be empty"):
            json_to_csv([])
    
    def test_non_list_input_raises_value_error(self):
        with pytest.raises(ValueError, match="Input data must be a list"):
            json_to_csv({"id": 1})
    
    def test_non_dict_items_raises_value_error(self):
        with pytest.raises(ValueError, match="All items in data must be dictionaries"):
            json_to_csv([1, 2, 3])
    
    def test_duplicate_column_order_raises_value_error(self):
        """Test that duplicate column names in column_order raise an error."""
        data = [{"id": 1, "name": "Alice", "age": 30}]
        with pytest.raises(ValueError, match="column_order contains duplicate column names"):
            json_to_csv(data, column_order=["id", "name", "id"])
    
    def test_audit_data_example(self):
        """Test with realistic audit data structure."""
        data = [
            {
                "audit_id": "AUD-001",
                "timestamp": "2024-01-15T10:30:00Z",
                "user": "admin@example.com",
                "action": "CREATE",
                "resource": "evidence_pack",
                "details": {
                    "pack_id": "EP-123",
                    "control_set": "SOC2",
                    "status": "generated"
                },
                "metadata": {
                    "ip_address": "192.168.1.1",
                    "user_agent": "Mozilla/5.0"
                },
                "tags": ["compliance", "audit", "soc2"]
            },
            {
                "audit_id": "AUD-002",
                "timestamp": "2024-01-15T11:00:00Z",
                "user": "user@example.com",
                "action": "UPDATE",
                "resource": "control",
                "details": {
                    "control_id": "CTRL-456",
                    "changes": ["enabled", "frequency"]
                },
                "metadata": None,
                "tags": []
            }
        ]
        
        result = json_to_csv(data)
        lines = result.strip().split('\n')
        
        # Should have header + 2 rows
        assert len(lines) == 3
        
        # Check complex fields are JSON formatted
        row1 = lines[1]
        assert '"pack_id"' in row1
        assert '"EP-123"' in row1
        assert '"SOC2"' in row1
        assert '"compliance"' in row1
        
        row2 = lines[2]
        assert '"control_id"' in row2
        assert '"CTRL-456"' in row2
        assert "[]" in row2  # Empty tags array
    
    def test_special_characters_in_strings(self):
        """Test handling of CSV special characters."""
        data = [
            {
                "id": 1,
                "description": "This has a comma, in it",
                "note": 'This has "quotes" in it',
                "multiline": "Line 1\nLine 2"
            }
        ]
        
        result = json_to_csv(data)
        lines = result.strip().split('\n')
        
        # CSV should handle special characters properly - should be 2 lines (header + 1 row)
        assert len(lines) == 2  # Newlines normalized, so single-line row
        
        # Check that quotes in strings are preserved (CSV writer handles escaping)
        row = lines[1]
        assert 'quotes' in row.lower()
        
        # Check that newlines are normalized to spaces
        assert "Line 1 Line 2" in row
        assert "\n" not in row  # No actual newlines in the data


class TestCsvStringForS3Upload:
    """Tests verifying CSV string is suitable for S3 upload/streaming."""
    
    def test_returns_string_type(self):
        """CSV output should be a string for easy S3 upload."""
        data = [{"id": 1, "name": "test"}]
        result = json_to_csv(data)
        
        assert isinstance(result, str)
    
    def test_string_can_be_encoded_to_bytes(self):
        """CSV string should be encodable to bytes for S3 upload."""
        data = [{"id": 1, "name": "test"}]
        csv_string = json_to_csv(data)
        
        # This is how it would be uploaded to S3
        csv_bytes = csv_string.encode('utf-8')
        
        assert isinstance(csv_bytes, bytes)
        assert len(csv_bytes) > 0
    
    def test_handles_unicode_characters(self):
        """CSV should handle unicode for international data."""
        data = [
            {"id": 1, "name": "José", "city": "São Paulo"},
            {"id": 2, "name": "李明", "city": "北京"}
        ]
        
        csv_string = json_to_csv(data)
        csv_bytes = csv_string.encode('utf-8')
        
        # Should decode back correctly
        decoded = csv_bytes.decode('utf-8')
        assert "José" in decoded
        assert "李明" in decoded
    
    def test_csv_string_is_not_empty(self):
        """CSV string should contain data."""
        data = [{"id": 1}]
        result = json_to_csv(data)
        
        assert len(result) > 0
        assert result.strip() != ""
    
    def test_csv_string_has_proper_line_endings(self):
        """CSV should have proper line structure."""
        data = [{"id": 1}, {"id": 2}]
        result = json_to_csv(data)
        
        lines = result.strip().split('\n')
        assert len(lines) == 3  # Header + 2 rows
    
    def test_logging_info_called_on_success(self, caplog):
        """Should log success message with row/column count."""
        import logging
        caplog.set_level(logging.INFO)
        
        data = [{"id": 1, "name": "test"}]
        json_to_csv(data)
        
        # Check that logging occurred
        assert len(caplog.records) > 0
        assert "Generated CSV" in caplog.text
        assert "1 rows" in caplog.text
        assert "2 columns" in caplog.text


class TestAcceptanceCriteria:
    """Tests verifying the acceptance criteria from the story."""
    
    def test_ac1_accepts_array_of_input(self):
        """AC1: Accepts an array of input which will be converted to a CSV."""
        data = [
            {"field1": "value1"},
            {"field1": "value2"},
            {"field1": "value3"}
        ]
        
        result = json_to_csv(data)
        assert result is not None
        assert isinstance(result, str)
        lines = result.strip().split('\n')
        assert len(lines) == 4  # Header + 3 rows
    
    def test_ac2_each_attribute_corresponds_to_column(self):
        """AC2: Each attribute corresponds to a column."""
        data = [
            {"id": 1, "name": "Alice", "age": 30, "email": "alice@test.com"}
        ]
        
        result = json_to_csv(data)
        lines = result.strip().split('\n')
        
        header = lines[0]
        # All attributes should be columns
        assert "id" in header
        assert "name" in header
        assert "age" in header
        assert "email" in header
    
    def test_ac3_complex_attributes_flattened_as_string(self):
        """AC3: Complex attribute will be kept as one column and flattened out as a string."""
        data = [
            {
                "id": 1,
                "user": "John",
                "details": {"age": 30, "role": "admin"},
                "tags": ["a", "b", "c"]
            }
        ]
        
        result = json_to_csv(data)
        lines = result.strip().split('\n')
        
        row = lines[1]
        
        # Complex fields should be JSON formatted
        # Object format: {"key":value, "key":value}
        assert "{" in row and "}" in row
        assert '"age"' in row
        assert '30' in row
        assert '"role"' in row
        
        # Array format: ["item", "item", "item"]
        assert "[" in row and "]" in row
        assert '"a"' in row
        
        # Should NOT have backslash escaping (CSV writer doubles quotes)
        assert "\\" not in row
    
    def test_json_format_without_backslash_escaping(self):
        """Verify JSON format without backslash escaping in CSV."""
        data = [
            {
                "config": {"setting1": "value1", "setting2": "value2"}
            }
        ]
        
        result = json_to_csv(data)
        
        # Should NOT contain backslash escaping (CSV RFC 4180 doubles quotes)
        assert '\\"' not in result  # No escaped quotes
        assert '\\n' not in result  # No escaped newlines
        assert '\\t' not in result  # No escaped tabs
        
        # Should contain JSON format with keys quoted
        assert '"setting1"' in result
        assert '"value1"' in result
