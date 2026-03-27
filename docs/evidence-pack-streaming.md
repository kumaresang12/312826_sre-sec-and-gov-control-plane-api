# Evidence Pack Streaming to S3

## Overview

This feature provides capabilities for creating and managing evidence pack ZIP files in AWS S3. It allows adding multiple files to a ZIP archive on a per-file basis using a download→modify→upload approach.

**Implementation Note:** The current implementation downloads the entire ZIP file into memory (BytesIO), adds the new file, then re-uploads the complete archive to S3. This approach has memory limitations and is suitable for small to medium-sized evidence packs (typically under 500MB). For very large evidence collections, consider alternative approaches or batch operations.

**Supported Formats:**
- 📊 **CSV**: Audit log exports for compliance verification
- 📄 **JSON**: Machine-readable evidence for GRC tool integration
- 📑 **PDF**: Customer-facing compliance reports and documentation

**Key Features:**
- ✅ **In-Memory Operations**: All operations performed in-memory to avoid disk I/O
- ✅ **Flexible Structure**: Organized by control sets and control IDs
- ✅ **Incremental File Addition**: Add files one at a time (each operation downloads and re-uploads the full archive)
- ⚠️ **Size Considerations**: Best suited for archives under 500MB due to memory constraints

## Architecture

### Components

```
data/
├── storageAdapter.py          # Abstract interface
└── storage/
    ├── __init__.py
    └── s3.py                  # S3 implementation
```

### Design Pattern

The implementation uses the **Adapter Pattern** to provide a consistent interface for different storage backends. Currently, S3 is implemented, but the interface allows for future Azure Blob, GCS, or other storage implementations.

### ZIP Structure

Evidence packs are organized hierarchically with three supported formats:

```
evidence-pack-{pack_id}.zip
├── control-{control_id}/
│   ├── audit_logs.csv              # Audit log exports
│   ├── evidence_config.json        # GRC tool integration data
│   └── compliance_report.pdf       # Customer-facing reports
└── control-{another_control_id}/
    ├── event_logs.csv
    └── control_report.pdf
```

**Example Evidence Pack:**
```
evidence-pack-2024-Q1-audit.zip
├── control-AC-01/
│   ├── audit_events.csv                    # CSV: Audit log export
│   ├── evidence_config.json                # JSON: GRC integration
│   └── access_control_report.pdf           # PDF: Compliance report
├── control-REC-02/
│   ├── recovery_audit.csv                  # CSV: Recovery events
│   └── disaster_recovery_plan.pdf          # PDF: DR documentation
└── control-DSS-01/
    ├── security_events.csv                 # CSV: Security audit logs
    ├── encryption_evidence.json            # JSON: Technical evidence
    └── pci_compliance_report.pdf           # PDF: PCI certification
```

## Configuration

### Environment Variables

Add the following to your environment or `.env` file:

```bash
# Required
AWS_S3_BUCKET_NAME=<UPDATE_S3_BUCKET_NAME>

# Optional (uses default AWS credentials if not provided)
AWS_ACCESS_KEY_ID=your_access_key
AWS_SECRET_ACCESS_KEY=your_secret_key
AWS_REGION=us-east-1
```

### Configuration in Code

The configuration is defined in [app/config.py](../app/config.py):

```python
"aws": {
    "s3": {
        "bucketName": os.getenv("AWS_S3_BUCKET_NAME", "riai-evidence-packs"),
        "region": os.getenv("AWS_REGION", "us-east-1"),
        "accessKeyId": os.getenv("AWS_ACCESS_KEY_ID", ""),
        "secretAccessKey": os.getenv("AWS_SECRET_ACCESS_KEY", "")
    }
}
```

## Usage

### Initialization

```python
from app.config import get_config
from data.storage.s3 import S3StorageAdapter

# Get configuration
config = get_config()

# Initialize S3 storage adapter
storage = S3StorageAdapter(config["aws"]["s3"])
```

### Upload Files to Evidence Pack

The adapter supports three formats for different compliance needs:
- **CSV**: Audit log exports
- **JSON**: Machine-readable evidence for GRC tools
- **PDF**: Customer-facing compliance reports

#### Upload CSV Audit Log Export

```python
# CSV audit log for compliance verification
csv_data = b"timestamp,user,action,resource,decision\n2024-03-18T10:15:30Z,user123,GET,/api/users,allow\n2024-03-18T10:16:45Z,user456,POST,/api/data,deny"

url = storage.zipUploadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-AC-01/audit_events.csv",
    file_content=csv_data
)

# Returns: "s3://riai-evidence-packs/evidence-pack-2024-Q1-audit.zip"
print(f"Evidence pack created: {url}")
```

#### Upload JSON for GRC Integration

```python
import json

# JSON evidence configuration for external GRC tools
evidence_config = {
    "type": "audit_event",
    "pattern": "policy.decision.made",
    "description": "Policy decision audit events",
    "control_id": "AC-01",
    "compliance_framework": "SOC2"
}
json_bytes = json.dumps(evidence_config, indent=2).encode('utf-8')

url = storage.zipUploadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-AC-01/evidence_config.json",
    file_content=json_bytes
)
```

#### Upload PDF Compliance Report

```python
# PDF customer-facing compliance report
# (Assume pdf_generator creates the PDF bytes)
from reportlab.pdfgen import canvas
from io import BytesIO

pdf_buffer = BytesIO()
pdf_canvas = canvas.Canvas(pdf_buffer)
pdf_canvas.drawString(100, 750, "Access Control Compliance Report")
pdf_canvas.drawString(100, 730, "Control ID: AC-01")
pdf_canvas.drawString(100, 710, "Status: Compliant")
pdf_canvas.save()
pdf_bytes = pdf_buffer.getvalue()

url = storage.zipUploadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-AC-01/access_control_report.pdf",
    file_content=pdf_bytes
)
```

#### Upload Multiple Evidence Files

```python
# Complete evidence pack with all three formats
pack_id = "2024-Q1-audit"

# 1. CSV audit log
storage.zipUploadStreaming(
    pack_id=pack_id,
    file_path="control-AC-01/audit_events.csv",
    file_content=b"timestamp,user,action\n..."
)

# 2. JSON with filter for GRC tools
evidence_with_filter = {
    "type": "audit_event",
    "pattern": "policy.decision.denied",
    "filter": {"reason_code": "CROSS_REGION"},
    "description": "Cross-region denial events"
}
storage.zipUploadStreaming(
    pack_id=pack_id,
    file_path="control-AC-01/cross_region_denials.json",
    file_content=json.dumps(evidence_with_filter).encode('utf-8')
)

# 3. PDF compliance report
storage.zipUploadStreaming(
    pack_id=pack_id,
    file_path="control-AC-01/soc2_compliance.pdf",
    file_content=pdf_bytes
)
```

#### Upload to Different Controls

```python
# Add files for different control
url = storage.zipUploadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-REC-02/recovery_audit.csv",
    file_content=b"timestamp,system,status\n2024-01-15,backup-1,success"
)

# Returns same URL - file appended to existing ZIP
print(f"File added to: {url}")
```

#### Multiple Control Sets

```python
# Add file from different control set to same pack
url = storage.zipUploadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-DSS-01/data_security_audit.csv",
    file_content=b"timestamp,event,encrypted\n2024-01-15,access,true"
)
```

### Download Files from Evidence Pack

The download method returns raw bytes. Process based on file type:

#### Download CSV Audit Logs

```python
import csv
import io

# Download CSV audit log export
csv_bytes = storage.zipDownloadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-AC-01/audit_events.csv"
)

# Parse as CSV
csv_text = csv_bytes.decode('utf-8')
reader = csv.DictReader(io.StringIO(csv_text))

# Process audit events
for row in reader:
    print(f"{row['timestamp']}: {row['user']} {row['action']} {row['resource']}")
```

#### Download JSON Evidence for GRC Tools

```python
import json

# Download JSON evidence configuration
json_bytes = storage.zipDownloadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-AC-01/evidence_config.json"
)

# Parse and use in GRC tool integration
evidence_data = json.loads(json_bytes.decode('utf-8'))
print(f"Evidence Type: {evidence_data['type']}")
print(f"Pattern: {evidence_data['pattern']}")
print(f"Description: {evidence_data['description']}")

# Check for filters (used in GRC workflows)
if 'filter' in evidence_data:
    print(f"Filter Criteria: {evidence_data['filter']}")
    
# Send to external GRC tool
# grc_client.submit_evidence(evidence_data)
```

#### Download PDF Compliance Report

```python
# Download PDF compliance report for customer
pdf_bytes = storage.zipDownloadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-AC-01/access_control_report.pdf"
)

# Save for customer delivery
with open("SOC2_AC-01_Compliance_Report.pdf", "wb") as f:
    f.write(pdf_bytes)
    
# Or send via email
# email_client.send_attachment("customer@example.com", pdf_bytes)
```

#### Batch Download Multiple Evidence Files

```python
# Download all evidence types for a control
pack_id = "2024-Q1-audit"

# CSV audit logs
csv_data = storage.zipDownloadStreaming(
    pack_id=pack_id,
    file_path="control-AC-01/audit_events.csv"
)

# JSON evidence
json_data = storage.zipDownloadStreaming(
    pack_id=pack_id,
    file_path="control-AC-01/evidence_config.json"
)

# PDF report
pdf_data = storage.zipDownloadStreaming(
    pack_id=pack_id,
    file_path="control-AC-01/compliance_report.pdf"
)

# Process all formats
print(f"Downloaded {len(csv_data)} bytes of CSV")
print(f"Downloaded {len(json_data)} bytes of JSON")
print(f"Downloaded {len(pdf_data)} bytes of PDF")
print(csv_text)
```

### Get Presigned URL and ETag

```python
# Generate a presigned download URL and retrieve the ETag checksum
url, etag = storage.get_presigned_url_and_etag("2024-Q1-audit")
print(url)   # "https://riai-evidence-packs.s3.amazonaws.com/evidence-pack-2024-Q1-audit.zip?..."
print(etag)  # "a1b2c3d4e5f6"
```

## API Reference

### StorageAdapter Interface

```python
class StorageAdapter(ABC):
    @property
    def streaming(self) -> bool:
        """Returns True if adapter supports streaming."""
        
    def zipUploadStreaming(
        pack_id: str,
        file_path: str,
        file_content: bytes
    ) -> str:
        """
        Upload file to ZIP archive using streaming.
        
        Args:
            pack_id: Unique identifier for evidence pack
            file_path: Full path of the file within the zip
                      (e.g., "control-AC-01/audit.csv")
            file_content: Binary content of file
            
        Returns:
            S3 URL of the ZIP file
        """
        
    def zipDownloadStreaming(
        pack_id: str,
        file_path: str
    ) -> bytes:
        """
        Download specific file from ZIP archive.
        
        Args:
            pack_id: Unique identifier for evidence pack
            file_path: Full path of the file within the zip
            
        Returns:
            Binary content of the file
            
        Raises:
            FileNotFoundError: If ZIP or file doesn't exist
        """
```


### S3StorageAdapter

All methods from `StorageAdapter` interface, plus:

```python
def get_presigned_url_and_etag(pack_id: str, expires_in: int = 3600) -> tuple[str, str]:
    """
    Generate a presigned download URL and retrieve the ETag for the pack archive.
    Returns (presigned_url, etag).
    Raises FileNotFoundError if the archive does not exist.
    """
```

## Error Handling

### Common Errors and Solutions

#### ValueError: "pack_id is required"
**Cause:** Missing or empty pack_id parameter  
**Solution:** Provide a non-empty pack_id

```python
# ❌ Wrong
storage.zipUploadStreaming(pack_id="", ...)

# ✅ Correct
storage.zipUploadStreaming(pack_id="2024-Q1-audit", ...)
```

#### ValueError: "file_content must be bytes"
**Cause:** Passing string instead of bytes  
**Solution:** Encode string to bytes

```python
# ❌ Wrong
storage.zipUploadStreaming(..., file_content="csv data")

# ✅ Correct
storage.zipUploadStreaming(..., file_content=b"csv data")
# or
storage.zipUploadStreaming(..., file_content="csv data".encode('utf-8'))
```

#### FileNotFoundError: "Zip file not found"
**Cause:** Attempting to download from non-existent evidence pack  
**Solution:** Ensure pack_id exists (create it with upload first)

#### ClientError: S3 permissions
**Cause:** Insufficient AWS permissions  
**Solution:** Ensure IAM role/user has these permissions:
- `s3:GetObject`
- `s3:PutObject`
- `s3:HeadObject`

## Testing

### Run Unit Tests

```bash
# Install test dependencies
pip install -r requirements.txt

# Run tests with coverage
pytest tests/test_storageAdapter.py tests/test_s3_storage.py -v --cov=data

# Generate HTML coverage report
pytest tests/test_storageAdapter.py tests/test_s3_storage.py --cov=data --cov-report=html

# View coverage report
open htmlcov/index.html  # macOS/Linux
start htmlcov/index.html  # Windows
```

### Test Example

```python
import pytest
from unittest.mock import patch
from data.storage.s3 import S3StorageAdapter

def test_upload_and_download():
    """Integration test for upload/download workflow."""
    config = {
        "bucketName": "test-bucket",
        "region": "us-east-1"
    }
    
    with patch('boto3.client'):
        adapter = S3StorageAdapter(config)
        
        # Mock S3 operations...
        url = adapter.zipUploadStreaming(
            pack_id="test-pack",
            file_path="control-AC-01/test.csv",
            file_content=b"test,data"
        )
        
        assert "evidence-pack-test-pack.zip" in url
```

## Performance Considerations

### Memory Usage

- **Current Implementation**: Downloads the entire ZIP into memory (`io.BytesIO`), modifies it, and re-uploads
- **Memory Requirement**: Approximately 2-3x the ZIP file size is held in memory during operations
- **Recommended Limit**: Best suited for evidence packs under 500MB
- **Large Packs**: For ZIPs over 500MB, consider batch processing or splitting into multiple packs

### Network Efficiency

- Uses boto3's automatic multipart upload for large files (>5MB)
- Each file addition requires downloading and re-uploading the entire ZIP
- Compression reduces network transfer time but increases CPU usage

### Optimization Tips

1. **Batch Operations**: Group related files and upload in sequence to minimize round trips
2. **File Size**: Keep individual files reasonable (<10MB per file) 
3. **Pack Size**: Monitor total pack size; split packs before they exceed 500MB
4. **Concurrent Uploads**: Different pack_ids can be uploaded concurrently (each is independent)
5. **Minimize Appends**: Plan file additions to reduce the number of download-modify-upload cycles

## Architectural Decisions

### Why Download → Modify → Upload?

**Limitation**: S3 doesn't support direct ZIP file modification or appending. ZIP files require updating the central directory at the end of the file, which isn't possible with S3's append-only model.

**Current Implementation**: 
1. Download the entire existing ZIP into memory
2. Create a new ZIP in memory with all existing files + the new file
3. Upload the complete modified ZIP back to S3

**Trade-offs**:
- ✅ Simple implementation that works with standard S3 operations
- ✅ Reliable and atomic updates (no partial state)
- ✅ Works well for small to medium evidence packs (<500MB)
- ⚠️ Memory intensive: requires 2-3x ZIP size in RAM during operations
- ⚠️ Network intensive: re-uploads entire archive on each file addition
- ❌ Not suitable for very large ZIPs (>500MB) due to memory constraints

**Future Optimization Options**: For very large packs, consider:
- Storing files individually in S3 with a separate manifest file
- Using S3 multipart operations with ZIP64 format for truly large archives
- Database-backed tracking of pack contents with on-demand ZIP generation
- Setting a hard limit on pack size and enforcing pack splits

### Why Adapter Pattern?

The adapter pattern allows:
- Easy migration to different storage backends (Azure, GCS, etc.)
- Consistent interface regardless of implementation
- Testability through mocking
- Configuration-driven storage selection

### File Path Structure

The `file_path` parameter gives you complete control over the internal structure of the ZIP archive. You can organize files however you prefer.

**Recommended Format**: `control-{control_id}/{file_name}`

**Example**:
```python
storage.zipUploadStreaming(
    pack_id="2024-Q1-audit",
    file_path="control-AC-01/audit_events.csv",
    file_content=csv_data
)
```

**Benefits of this structure**:
- Clear hierarchical organization
- Easy to navigate manually
- Supports multiple control sets in one pack
- Prevents file name conflicts
- Consistent with compliance documentation standards

**Alternative structures are also supported**:
```python
# Flat structure
file_path="audit_events.csv"

# Nested directories
file_path="2024/Q1/control-AC-01/audit_events.csv"

# Custom hierarchy
file_path="compliance/soc2/access-control/logs.csv"
```

## Troubleshooting

### Issue: "Cannot connect to S3"
**Check:**
- AWS credentials are configured
- Network connectivity to S3
- Region matches bucket region

### Issue: "Bucket does not exist"
**Solution:**
```bash
aws s3 mb s3://your-bucket-name --region us-east-1
```

### Issue: "Access Denied"
**Check IAM policy:**
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:PutObject",
        "s3:HeadObject"
      ],
      "Resource": "arn:aws:s3:::riai-evidence-packs/*"
    }
  ]
}
```

### Issue: Large ZIP operations are slow
**Solutions:**
- Split into multiple smaller packs
- Use parallel uploads for different packs
- Consider S3 Transfer Acceleration
- Monitor network bandwidth

## Future Enhancements

Potential improvements for future iterations:

1. **Pack Finalization**: Mark packs as "sealed" to prevent further modifications
2. **Metadata Storage**: Store pack metadata (creation time, file count, etc.)
3. **Compression Levels**: Configurable compression for trade-off between size and speed
4. **Progress Callbacks**: Report upload/download progress for large files
5. **Delta Updates**: Only upload changed portions of large ZIPs
6. **Multi-Backend**: Support multiple storage backends simultaneously
7. **Encryption**: Client-side encryption before upload
8. **Versioning**: Support multiple versions of evidence packs

## Support

For issues or questions:
- Check the test files: `tests/test_storageAdapter.py` and `tests/test_s3_storage.py`
- Review code documentation in `data/storageAdapter.py` and `data/storage/s3.py`
- Contact the development team

## Related Documentation

- [Bruno Collection Local Testing](bruno-collection-local-testing.md)
- [Main README](../README.md)
- AWS S3 Documentation: https://docs.aws.amazon.com/s3/
- boto3 Documentation: https://boto3.amazonaws.com/v1/documentation/api/latest/index.html
